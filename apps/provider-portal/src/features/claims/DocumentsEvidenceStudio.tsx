import { useState, useEffect, useRef, type DragEvent, type ChangeEvent } from 'react';
import {
  Upload,
  FileText,
  CheckCircle2,
  AlertCircle,
  AlertTriangle,
  RefreshCw,
  Sparkles,
  Paperclip,
  Clock,
  Layers,
  ChevronDown,
  ChevronUp,
  History,
  Copy,
  Info,
  X,
  FileCheck2,
  FileSpreadsheet,
  File,
} from 'lucide-react';
import {
  type ClaimDocumentItem,
  type DocumentCategory,
  type DocumentIntelligenceResult,
  type A08DocumentVersion,
  DOCUMENT_CATEGORY_LABELS,
  ALLOWED_EXTENSIONS,
  MAX_FILE_SIZE_BYTES,
  fetchClaimDocuments,
  uploadClaimDocument,
  processDocumentWithA09,
  fetchDocumentVersions,
  getLatestIntelligenceResult,
} from '../../services/documentsApi';

interface DocumentsEvidenceStudioProps {
  claimId: string;
  disputeId?: string | null;
  organizationId: string;
  onDocumentChange?: () => void;
}

interface QueuedUploadItem {
  id: string;
  file: File;
  category: DocumentCategory;
  notes: string;
  status: 'PENDING' | 'UPLOADING' | 'SUCCESS' | 'DUPLICATE' | 'ERROR';
  errorMessage?: string;
  retryable?: boolean;
  duplicateMessage?: string;
}

function formatBytes(bytes: number): string {
  if (bytes === 0) return '0 Bytes';
  const k = 1024;
  const sizes = ['Bytes', 'KB', 'MB', 'GB'];
  const i = Math.floor(Math.log(bytes) / Math.log(k));
  return `${parseFloat((bytes / Math.pow(k, i)).toFixed(2))} ${sizes[i]}`;
}

function formatDate(dateStr: string | null | undefined): string {
  if (!dateStr) return 'Not recorded';
  try {
    return new Date(dateStr).toLocaleString(undefined, {
      month: 'short',
      day: 'numeric',
      year: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
    });
  } catch {
    return dateStr;
  }
}

export function DocumentsEvidenceStudio({
  claimId,
  disputeId,
  organizationId,
  onDocumentChange,
}: DocumentsEvidenceStudioProps) {
  const [documents, setDocuments] = useState<ClaimDocumentItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Upload state
  const [isDragging, setIsDragging] = useState(false);
  const [selectedCategory, setSelectedCategory] = useState<DocumentCategory>('CLINICAL_RECORD');
  const [uploadQueue, setUploadQueue] = useState<QueuedUploadItem[]>([]);
  const [isUploading, setIsUploading] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  // A09 Processing state
  const [processingDocIds, setProcessingDocIds] = useState<Set<string>>(new Set());
  const [a09Feedback, setA09Feedback] = useState<{
    docId: string;
    type: 'success' | 'error';
    message: string;
  } | null>(null);

  // In-memory cache for intelligence results returned from explicit execution
  const [localIntelligence, setLocalIntelligence] = useState<Record<string, DocumentIntelligenceResult>>({});

  // Expanded document view for A09 intelligence details
  const [expandedDocId, setExpandedDocId] = useState<string | null>(null);

  // Versions modal/sheet
  const [versionDocId, setVersionDocId] = useState<string | null>(null);
  const [versions, setVersions] = useState<A08DocumentVersion[]>([]);
  const [loadingVersions, setLoadingVersions] = useState(false);
  const [versionsError, setVersionsError] = useState('');

  // Filter
  const [categoryFilter, setCategoryFilter] = useState<string>('ALL');

  // Copy feedback
  const [copiedValue, setCopiedValue] = useState<string | null>(null);

  // Load documents associated with this canonical claim
  const loadDocuments = async () => {
    try {
      setLoading(true);
      setError(null);
      const docs = await fetchClaimDocuments(claimId, organizationId);
      setDocuments(docs);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to retrieve claim documents.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadDocuments();
  }, [claimId, organizationId]);

  // Handle Drag & Drop
  const handleDragOver = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    e.stopPropagation();
    setIsDragging(true);
  };

  const handleDragLeave = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    e.stopPropagation();
    setIsDragging(false);
  };

  const handleDrop = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    e.stopPropagation();
    setIsDragging(false);
    if (e.dataTransfer.files && e.dataTransfer.files.length > 0) {
      addFilesToQueue(Array.from(e.dataTransfer.files));
    }
  };

  const handleFileInputChange = (e: ChangeEvent<HTMLInputElement>) => {
    if (e.target.files && e.target.files.length > 0) {
      addFilesToQueue(Array.from(e.target.files));
    }
    // reset input so the same file can be re-selected if needed
    e.target.value = '';
  };

  const suggestCategoryFromFilename = (filename: string, fallback: DocumentCategory): DocumentCategory => {
    const lower = filename.toLowerCase();
    if (lower.includes('era') || lower.includes('eob') || lower.includes('remittance') || lower.includes('835') || lower.includes('payment_advice')) {
      return 'EOB_REMITTANCE';
    }
    if (lower.includes('fee_schedule') || lower.includes('contract') || lower.includes('agreement')) {
      return 'CONTRACT_DOCUMENT';
    }
    if (lower.includes('encounter') || lower.includes('clinical') || lower.includes('medical_record')) {
      return 'CLINICAL_RECORD';
    }
    if (lower.includes('auth') || lower.includes('referral')) {
      return 'PRIOR_AUTHORIZATION';
    }
    if (lower.includes('denial') || lower.includes('adjustment_notice')) {
      return 'DENIAL_LETTER';
    }
    if (lower.includes('appeal')) {
      return 'APPEAL_RESPONSE';
    }
    if (lower.includes('itemized') || lower.includes('837')) {
      return 'ADDITIONAL_SUPPORTING_EVIDENCE';
    }
    return fallback;
  };

  const addFilesToQueue = (files: File[]) => {
    const newItems: QueuedUploadItem[] = files.map((file) => {
      const ext = `.${file.name.split('.').pop()?.toLowerCase()}`;
      let validationError: string | undefined;

      if (!ALLOWED_EXTENSIONS.includes(ext as typeof ALLOWED_EXTENSIONS[number])) {
        validationError = `Unsupported file type "${ext}". Supported: ${ALLOWED_EXTENSIONS.join(', ')}`;
      } else if (file.size > MAX_FILE_SIZE_BYTES) {
        validationError = `File exceeds 25 MB limit (${formatBytes(file.size)}).`;
      } else if (file.size === 0) {
        validationError = 'File cannot be empty (0 bytes).';
      }

      return {
        id: `${file.name}-${Date.now()}-${Math.random()}`,
        file,
        category: suggestCategoryFromFilename(file.name, selectedCategory),
        notes: '',
        status: validationError ? 'ERROR' : 'PENDING',
        errorMessage: validationError,
      };
    });

    setUploadQueue((prev) => [...prev, ...newItems]);
  };

  const updateQueueItemCategory = (id: string, category: DocumentCategory) => {
    setUploadQueue((prev) => prev.map((item) => (item.id === id ? { ...item, category } : item)));
  };

  const removeQueueItem = (id: string) => {
    setUploadQueue((prev) => prev.filter((item) => item.id !== id));
  };

  // Upload Queue Processor
  const processUploadQueue = async () => {
    if (isUploading || uploadQueue.length === 0) return;
    setIsUploading(true);

    const updatedQueue = uploadQueue.map(item => ({ ...item }));

    for (let i = 0; i < updatedQueue.length; i++) {
      const item = updatedQueue[i];
      if (item.status !== 'PENDING' && !(item.status === 'ERROR' && item.retryable)) continue;

      // Mark uploading
      item.status = 'UPLOADING';
      setUploadQueue(updatedQueue.map(entry => ({ ...entry })));

      try {
        const response = await uploadClaimDocument(
          claimId,
          item.file,
          item.category,
          organizationId,
          disputeId,
          item.notes || undefined
        );

        if (response.duplicate) {
          item.status = 'DUPLICATE';
          item.duplicateMessage = response.message || 'Duplicate document detected (content hash already exists).';
        } else {
          item.status = 'SUCCESS';
        }
      } catch (err) {
        item.status = 'ERROR';
        item.retryable = true;
        item.errorMessage = err instanceof Error ? err.message : 'Upload failed.';
      }

      setUploadQueue(updatedQueue.map(entry => ({ ...entry })));
    }

    setIsUploading(false);
    // Refresh documents list
    await loadDocuments();
    onDocumentChange?.();
  };

  // Trigger A09 Intelligence on Demand
  const handleProcessWithA09 = async (doc: ClaimDocumentItem) => {
    const docId = doc.document_id;
    if (processingDocIds.has(docId)) return;

    setProcessingDocIds((prev) => new Set(prev).add(docId));
    setA09Feedback(null);

    try {
      const response = await processDocumentWithA09(docId, organizationId);
      if (response.success && response.result) {
        // Cache intelligence result locally
        setLocalIntelligence((prev) => ({
          ...prev,
          [docId]: response.result,
        }));
        // Auto-expand the processed document so user sees the extracted result immediately
        setExpandedDocId(docId);
        setA09Feedback({
          docId,
          type: 'success',
          message: `A09 extracted intelligence from "${doc.filename}". Classified as ${response.result.classification} (${Math.round(response.result.classification_confidence * 100)}% confidence).`,
        });
        // Reload documents from backend to synchronize persisted runs
        await loadDocuments();
        onDocumentChange?.();
      }
    } catch (err) {
      setA09Feedback({
        docId,
        type: 'error',
        message: err instanceof Error ? err.message : 'A09 intelligence processing failed.',
      });
    } finally {
      setProcessingDocIds((prev) => {
        const next = new Set(prev);
        next.delete(docId);
        return next;
      });
    }
  };

  // Open Versions Modal
  const handleViewVersions = async (docId: string) => {
    setVersionDocId(docId);
    setLoadingVersions(true);
    setVersionsError('');
    try {
      const v = await fetchDocumentVersions(docId, organizationId);
      setVersions(v);
    } catch (error) {
      setVersionsError(error instanceof Error ? error.message : 'Version history could not be loaded.');
    } finally {
      setLoadingVersions(false);
    }
  };

  const copyToClipboard = (val: string) => {
    void navigator.clipboard.writeText(val);
    setCopiedValue(val);
    setTimeout(() => setCopiedValue(null), 2000);
  };

  const filteredDocuments = documents.filter((doc) => {
    if (categoryFilter === 'ALL') return true;
    return doc.document_category === categoryFilter || doc.document_type === categoryFilter;
  });

  const getDocIcon = (category: string) => {
    switch (category) {
      case 'EOB_REMITTANCE':
        return <FileSpreadsheet className="w-4 h-4 text-emerald-600" />;
      case 'CONTRACT_DOCUMENT':
        return <FileCheck2 className="w-4 h-4 text-indigo-600" />;
      case 'CLINICAL_RECORD':
      case 'MEDICAL_NECESSITY':
        return <FileText className="w-4 h-4 text-blue-600" />;
      default:
        return <File className="w-4 h-4 text-slate-500" />;
    }
  };

  return (
    <div className="space-y-5 text-xs">
      {/* 1. Header Banner & Architecture Status */}
      <div className="p-4 rounded-xl border border-slate-200 bg-white space-y-2.5">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
          <div>
            <h3 className="text-sm font-black text-portal-ink flex items-center gap-1.5 uppercase tracking-wide">
              <Paperclip className="w-4 h-4 text-portal-accent" />
              Documents & Evidentiary Records (A08 Intake & A09 Intelligence)
            </h3>
            <p className="text-slate-500 text-xs mt-0.5">
              Secure evidentiary store strictly scoped to Canonical Claim{' '}
              <strong className="font-mono text-slate-700">{claimId}</strong>.
            </p>
          </div>
          <div className="flex items-center gap-2 self-start sm:self-auto">
            <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-[11px] font-bold border border-slate-200 bg-slate-50 text-slate-700">
              <Layers className="w-3.5 h-3.5 text-portal-accent" />
              A08 Intake → A09 Intelligence
            </span>
            <button
              type="button"
              onClick={() => void loadDocuments()}
              disabled={loading}
              className="p-1.5 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 text-slate-600 disabled:opacity-50"
              title="Refresh Documents"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
            </button>
          </div>
        </div>

        {/* Global Feedback Banner */}
        {a09Feedback && (
          <div
            className={`p-3 rounded-lg border flex items-start justify-between gap-2 ${a09Feedback.type === 'success'
                ? 'bg-emerald-50 text-emerald-900 border-emerald-200'
                : 'bg-rose-50 text-rose-900 border-rose-200'
              }`}
          >
            <div className="flex items-start gap-2">
              {a09Feedback.type === 'success' ? (
                <CheckCircle2 className="w-4 h-4 text-emerald-600 flex-shrink-0 mt-0.5" />
              ) : (
                <AlertCircle className="w-4 h-4 text-rose-600 flex-shrink-0 mt-0.5" />
              )}
              <span className="font-medium">{a09Feedback.message}</span>
            </div>
            <button
              type="button"
              onClick={() => setA09Feedback(null)}
              className="text-slate-400 hover:text-slate-600"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        )}
      </div>

      {/* 2. A08 Document Upload & Ingestion Interface */}
      <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-4 space-y-4">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
          <div>
            <h4 className="font-bold text-slate-800 flex items-center gap-1.5 text-xs">
              <Upload className="w-4 h-4 text-portal-accent" />
              Attach Evidentiary Documents (Agent A08)
            </h4>
            <p className="text-[11px] text-slate-500 mt-0.5">
              Drag-and-drop or browse files. Enforces 25 MB max limit and byte-level signature verification.
            </p>
          </div>

          <div className="flex items-center gap-2">
            <label className="text-[11px] font-semibold text-slate-600 whitespace-nowrap">Category:</label>
            <select
              value={selectedCategory}
              onChange={(e) => setSelectedCategory(e.target.value as DocumentCategory)}
              className="text-xs bg-white border border-slate-200 rounded-lg p-1.5 font-medium text-slate-700 focus:outline-none focus:ring-1 focus:ring-portal-accent"
            >
              {Object.entries(DOCUMENT_CATEGORY_LABELS).map(([cat, label]) => (
                <option key={cat} value={cat}>
                  {label}
                </option>
              ))}
            </select>
          </div>
        </div>

        {/* Drop Zone */}
        <div
          onDragOver={handleDragOver}
          onDragLeave={handleDragLeave}
          onDrop={handleDrop}
          onClick={() => fileInputRef.current?.click()}
          className={`border-2 border-dashed rounded-xl p-6 text-center cursor-pointer transition-all ${isDragging
              ? 'border-portal-accent bg-blue-50/70 scale-[1.01]'
              : 'border-slate-300 bg-white hover:border-portal-accent hover:bg-slate-50/50'
            }`}
        >
          <input
            ref={fileInputRef}
            type="file"
            multiple
            accept=".pdf,.png,.jpg,.jpeg,.docx,.xlsx"
            onChange={handleFileInputChange}
            className="hidden"
          />
          <div className="flex flex-col items-center justify-center space-y-2">
            <div className="w-10 h-10 rounded-full bg-blue-50 text-portal-accent flex items-center justify-center">
              <Upload className="w-5 h-5" />
            </div>
            <div>
              <p className="font-bold text-slate-700 text-xs">
                Drag and drop evidentiary files here, or <span className="text-portal-accent underline">Browse files</span>
              </p>
              <p className="text-[11px] text-slate-400 mt-0.5">
                Supported formats: PDF, PNG, JPG, DOCX, XLSX (Max 25 MB per file)
              </p>
            </div>
          </div>
        </div>

        {/* Upload Queue */}
        {uploadQueue.length > 0 && (
          <div className="space-y-2.5 pt-2 border-t border-slate-200">
            <div className="flex items-center justify-between">
              <span className="font-bold text-slate-700 text-[11px] uppercase tracking-wide">
                Upload Queue ({uploadQueue.length} {uploadQueue.length === 1 ? 'file' : 'files'})
              </span>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => setUploadQueue([])}
                  disabled={isUploading}
                  className="text-[11px] font-semibold text-slate-500 hover:text-slate-800 disabled:opacity-50"
                >
                  Clear Queue
                </button>
                <button
                  type="button"
                  onClick={() => void processUploadQueue()}
                  disabled={isUploading || !uploadQueue.some(item => item.status === 'PENDING' || (item.status === 'ERROR' && item.retryable))}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-portal-accent hover:bg-portal-accent-hover text-white font-bold text-xs transition-colors shadow-xs disabled:opacity-50"
                >
                  {isUploading ? (
                    <>
                      <RefreshCw className="w-3.5 h-3.5 animate-spin" />
                      <span>Ingesting with A08...</span>
                    </>
                  ) : (
                    <>
                      <Upload className="w-3.5 h-3.5" />
                      <span>Start Ingestion</span>
                    </>
                  )}
                </button>
              </div>
            </div>

            <div className="divide-y divide-slate-100 border border-slate-200 rounded-lg overflow-hidden bg-white">
              {uploadQueue.map((item) => (
                <div key={item.id} className="p-2.5 flex items-center justify-between text-xs">
                  <div className="flex items-center gap-2.5 min-w-0">
                    <FileText className="w-4 h-4 text-slate-400 flex-shrink-0" />
                    <div className="min-w-0">
                      <span className="font-bold text-slate-800 truncate block">{item.file.name}</span>
                      <span className="text-[10px] text-slate-400">
                        {formatBytes(item.file.size)} • {DOCUMENT_CATEGORY_LABELS[item.category]}
                      </span>
                    </div>
                  </div>

                  <div className="flex items-center gap-2 flex-shrink-0">
                    {item.status === 'PENDING' && (
                      <>
                        <select
                          aria-label={`Category for ${item.file.name}`}
                          value={item.category}
                          onChange={(e) => updateQueueItemCategory(item.id, e.target.value as DocumentCategory)}
                          disabled={isUploading}
                          className="text-[11px] bg-slate-50 border border-slate-200 rounded px-1.5 py-0.5 text-slate-700"
                        >
                          {Object.entries(DOCUMENT_CATEGORY_LABELS).map(([cat, label]) => (
                            <option key={cat} value={cat}>
                              {label}
                            </option>
                          ))}
                        </select>
                        <span className="px-2 py-0.5 rounded text-[10px] font-semibold bg-slate-100 text-slate-600">
                          Queued
                        </span>
                      </>
                    )}
                    {item.status === 'UPLOADING' && (
                      <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-semibold bg-blue-50 text-blue-700 animate-pulse">
                        <RefreshCw className="w-3 h-3 animate-spin" />
                        Ingesting...
                      </span>
                    )}
                    {item.status === 'SUCCESS' && (
                      <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-semibold bg-emerald-50 text-emerald-700 border border-emerald-200">
                        <CheckCircle2 className="w-3 h-3 text-emerald-600" />
                        Ingested (A08)
                      </span>
                    )}
                    {item.status === 'DUPLICATE' && (
                      <span
                        className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-semibold bg-amber-50 text-amber-800 border border-amber-200"
                        title={item.duplicateMessage}
                      >
                        <AlertTriangle className="w-3 h-3 text-amber-600" />
                        Duplicate (Hash Match)
                      </span>
                    )}
                    {item.status === 'ERROR' && (
                      <span
                        className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-semibold bg-rose-50 text-rose-700 border border-rose-200"
                        title={item.errorMessage}
                      >
                        <AlertCircle className="w-3 h-3 text-rose-600" />
                        Failed: {item.errorMessage}
                      </span>
                    )}

                    {!isUploading && (
                      <button
                        type="button"
                        onClick={() => removeQueueItem(item.id)}
                        className="p-1 hover:bg-slate-100 rounded text-slate-400 hover:text-slate-600"
                        title="Remove from queue"
                      >
                        <X className="w-3.5 h-3.5" />
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>

      {/* 3. Attached Documents Table & Management */}
      <div className="rounded-xl border border-slate-200 bg-white p-4 space-y-3.5">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 pb-3 border-b border-slate-100">
          <div>
            <h4 className="font-bold text-portal-ink text-xs uppercase tracking-wider flex items-center gap-1.5">
              <FileCheck2 className="w-4 h-4 text-portal-accent" />
              Attached Claim Evidence ({documents.length})
            </h4>
            <p className="text-[11px] text-slate-500 mt-0.5">
              Persisted evidentiary artifacts registered with canonical claim association.
            </p>
          </div>

          <div className="flex items-center gap-2">
            <span className="text-[10px] font-bold text-slate-400 uppercase">Filter:</span>
            <select
              value={categoryFilter}
              onChange={(e) => setCategoryFilter(e.target.value)}
              className="text-xs bg-slate-50 border border-slate-200 rounded-lg p-1.5 font-medium text-slate-700 focus:outline-none focus:ring-1 focus:ring-portal-accent"
            >
              <option value="ALL">All Categories ({documents.length})</option>
              {Object.entries(DOCUMENT_CATEGORY_LABELS).map(([cat, label]) => {
                const count = documents.filter((d) => d.document_category === cat || d.document_type === cat).length;
                return (
                  <option key={cat} value={cat}>
                    {label} ({count})
                  </option>
                );
              })}
            </select>
          </div>
        </div>

        {/* Documents List */}
        {loading && (
          <div className="p-6 text-center text-slate-500 flex items-center justify-center gap-2">
            <RefreshCw className="w-4 h-4 animate-spin text-portal-accent" />
            <span>Loading associated documents...</span>
          </div>
        )}

        {error && !loading && (
          <div className="p-4 rounded-lg bg-rose-50 border border-rose-200 text-rose-800 text-xs flex items-center gap-2">
            <AlertCircle className="w-4 h-4 text-rose-600 flex-shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {!loading && !error && filteredDocuments.length === 0 && (
          <div className="p-8 text-center border border-dashed border-slate-200 rounded-xl space-y-2">
            <Paperclip className="w-6 h-6 text-slate-300 mx-auto" />
            <p className="font-semibold text-slate-600">No documents found matching the filter.</p>
            <p className="text-[11px] text-slate-400">
              Attach clinical charts, EOB remittances, contracts, or denial notices above.
            </p>
          </div>
        )}

        {!loading && !error && filteredDocuments.length > 0 && (
          <div className="space-y-3">
            {filteredDocuments.map((doc) => {
              const intel = localIntelligence[doc.document_id] || getLatestIntelligenceResult(doc);
              const isProcessing = processingDocIds.has(doc.document_id);
              const isExpanded = expandedDocId === doc.document_id;
              const hasIntel = intel !== null;

              return (
                <div
                  key={doc.document_id}
                  className={`rounded-xl border transition-all ${isExpanded ? 'border-portal-accent bg-slate-50/40 shadow-xs' : 'border-slate-200 bg-white hover:border-slate-300'
                    }`}
                >
                  {/* Document Header Row */}
                  <div className="p-3.5 flex flex-col md:flex-row md:items-center justify-between gap-3">
                    <div className="flex items-start gap-3 min-w-0">
                      <div className="p-2 rounded-lg bg-slate-50 border border-slate-200 flex-shrink-0 mt-0.5">
                        {getDocIcon(doc.document_category)}
                      </div>

                      <div className="min-w-0 space-y-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-bold text-slate-900 text-xs break-all">{doc.filename}</span>
                          <span className="px-2 py-0.5 rounded text-[10px] font-semibold bg-slate-100 text-slate-700 border border-slate-200">
                            {DOCUMENT_CATEGORY_LABELS[doc.document_category as DocumentCategory] || doc.document_category}
                          </span>
                          {doc.is_duplicate && (
                            <span className="px-2 py-0.5 rounded text-[10px] font-bold bg-amber-50 text-amber-800 border border-amber-200">
                              Duplicate Hash
                            </span>
                          )}
                        </div>

                        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-slate-500">
                          <span>Size: <strong className="text-slate-700">{formatBytes(doc.file_size_bytes)}</strong></span>
                          <span>•</span>
                          <span>Uploaded: <strong className="text-slate-700">{formatDate(doc.created_at)}</strong></span>
                          <span>•</span>
                          <span className="font-mono text-[10px] text-slate-400 truncate max-w-[200px]" title={doc.content_sha256}>
                            SHA: {doc.content_sha256 ? `${doc.content_sha256.slice(0, 12)}...` : 'N/A'}
                          </span>
                        </div>
                      </div>
                    </div>

                    {/* Status & Actions Column */}
                    <div className="flex flex-wrap items-center gap-2 self-start md:self-auto">
                      {/* A09 Status Badge */}
                      {isProcessing ? (
                        <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[10px] font-bold bg-blue-50 text-blue-700 border border-blue-200 animate-pulse">
                          <RefreshCw className="w-3 h-3 animate-spin text-blue-600" />
                          A09 Running...
                        </span>
                      ) : hasIntel ? (
                        <span
                          className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-[10px] font-bold border ${intel.processing_status === 'COMPLETED'
                              ? 'bg-emerald-50 text-emerald-800 border-emerald-200'
                              : intel.processing_status === 'FAILED'
                                ? 'bg-rose-50 text-rose-800 border-rose-200'
                                : 'bg-amber-50 text-amber-800 border-amber-200'
                            }`}
                        >
                          <Sparkles className="w-3 h-3 text-emerald-600" />
                          {intel.processing_status === 'COMPLETED'
                            ? `A09 Extracted (${intel.classification})`
                            : intel.processing_status === 'FAILED'
                              ? 'A09 Failed'
                              : `A09 Partial (${intel.classification})`}
                        </span>
                      ) : (
                        <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-[10px] font-bold bg-slate-100 text-slate-600 border border-slate-200">
                          <Clock className="w-3 h-3 text-slate-400" />
                          Ready for A09
                        </span>
                      )}

                      {/* Action 1: Explicit Process with A09 Button */}
                      <button
                        type="button"
                        onClick={() => void handleProcessWithA09(doc)}
                        disabled={isProcessing}
                        className={`inline-flex items-center gap-1 px-3 py-1.5 rounded-lg text-xs font-bold transition-colors shadow-xs ${hasIntel
                            ? 'bg-slate-100 hover:bg-slate-200 text-slate-700 border border-slate-300'
                            : 'bg-indigo-600 hover:bg-indigo-700 text-white'
                          } disabled:opacity-50`}
                        title="Run Agent A09: Document Intelligence (OCR, entity extraction, financial consistency)"
                      >
                        <Sparkles className={`w-3.5 h-3.5 ${isProcessing ? 'animate-spin' : ''}`} />
                        <span>{isProcessing ? 'Processing...' : hasIntel ? 'Re-run A09' : 'Process with A09'}</span>
                      </button>

                      {/* Action 2: View Intelligence Details */}
                      {hasIntel && (
                        <button
                          type="button"
                          onClick={() => setExpandedDocId(isExpanded ? null : doc.document_id)}
                          className="p-1.5 rounded-lg border border-slate-200 bg-white hover:bg-slate-100 text-slate-600"
                          title={isExpanded ? 'Collapse Extracted Intelligence' : 'View Extracted Intelligence'}
                        >
                          {isExpanded ? <ChevronUp className="w-4 h-4" /> : <ChevronDown className="w-4 h-4" />}
                        </button>
                      )}

                      {/* Action 3: Versions Button */}
                      <button
                        type="button"
                        onClick={() => void handleViewVersions(doc.document_id)}
                        className="p-1.5 rounded-lg border border-slate-200 bg-white hover:bg-slate-100 text-slate-600"
                        title="View Document Version History"
                      >
                        <History className="w-4 h-4" />
                      </button>
                    </div>
                  </div>

                  {/* Expanded A09 Intelligence Detail View */}
                  {isExpanded && intel && (
                    <div className="border-t border-slate-200 p-4 bg-white rounded-b-xl space-y-4">
                      {/* Notice Disclaiming Canonical Overwrite */}
                      <div className="p-3 rounded-lg bg-indigo-50/70 border border-indigo-200 text-indigo-900 flex items-start gap-2">
                        <Info className="w-4 h-4 text-indigo-600 flex-shrink-0 mt-0.5" />
                        <div className="text-[11px] leading-relaxed">
                          <strong>A09 Extracted Evidence (Candidate Intelligence):</strong> Data below represents
                          automated extraction from this document artifact for evidentiary evaluation. It does{' '}
                          <strong>not</strong> silently overwrite canonical claim records or A02 verified financial snapshots.
                        </div>
                      </div>

                      {/* Summary Metrics */}
                      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5">
                        <div className="p-2.5 rounded-lg border border-slate-200 bg-slate-50/70">
                          <span className="text-[10px] font-bold text-slate-400 uppercase tracking-tight block">
                            Classification
                          </span>
                          <span className="text-xs font-bold text-slate-800 block mt-0.5">
                            {intel.classification}
                          </span>
                          <span className="text-[10px] text-slate-500">
                            Confidence: {Math.round(intel.classification_confidence * 100)}%
                            {(intel.classification === 'OTHER' || intel.classification_confidence < 0.5) && (
                              <span className="ml-1.5 px-1.5 py-0.5 rounded bg-amber-100 text-amber-800 font-semibold">
                                Needs Review
                              </span>
                            )}
                          </span>
                        </div>

                        <div className="p-2.5 rounded-lg border border-slate-200 bg-slate-50/70">
                          <span className="text-[10px] font-bold text-slate-400 uppercase tracking-tight block">
                            Document Scope
                          </span>
                          <span className="text-xs font-bold text-slate-800 block mt-0.5">
                            {intel.page_count} {intel.page_count === 1 ? 'Page' : 'Pages'}
                          </span>
                          <span className="text-[10px] text-slate-500">
                            {intel.indexed_chunk_count} Vector Chunks
                          </span>
                        </div>

                        <div className="p-2.5 rounded-lg border border-slate-200 bg-slate-50/70">
                          <span className="text-[10px] font-bold text-slate-400 uppercase tracking-tight block">
                            Extraction Status
                          </span>
                          <span className="text-xs font-bold text-emerald-700 block mt-0.5">
                            {intel.processing_status}
                          </span>
                          <span className="text-[10px] text-slate-500">
                            {intel.extracted_entities.length} Entities Found
                          </span>
                        </div>

                        <div className="p-2.5 rounded-lg border border-slate-200 bg-slate-50/70">
                          <span className="text-[10px] font-bold text-slate-400 uppercase tracking-tight block">
                            Execution Time
                          </span>
                          <span className="text-xs font-bold text-slate-700 block mt-0.5">
                            {formatDate(intel.processed_at)}
                          </span>
                          <span className="text-[10px] text-slate-500">Agent A09 Pipeline</span>
                        </div>
                      </div>

                      {/* Warnings if any */}
                      {intel.processing_warnings && intel.processing_warnings.length > 0 && (
                        <div className="p-2.5 rounded-lg bg-amber-50 border border-amber-200 text-amber-800 text-[11px] flex items-start gap-2">
                          <AlertTriangle className="w-4 h-4 text-amber-600 flex-shrink-0 mt-0.5" />
                          <div>
                            <span className="font-bold">Processing Warnings: </span>
                            <span>{intel.processing_warnings.join(', ')}</span>
                            {intel.processing_warnings.includes('VECTOR_INDEXING_FAILED') && (
                              <p className="text-[10px] text-amber-700 mt-0.5">
                                Optional vector indexing (Qdrant) was skipped; OCR text, classification, and extracted entities remain available.
                              </p>
                            )}
                          </div>
                        </div>
                      )}

                      {/* Financial Consistency Check (from A09 validator) */}
                      {intel.financial_validation && (
                        <div className="p-3 rounded-lg border border-slate-200 bg-slate-50/50 space-y-2">
                          <span className="font-bold text-slate-700 text-[11px] block flex items-center gap-1.5">
                            <FileCheck2 className="w-3.5 h-3.5 text-indigo-700" />
                            A09 Financial Mathematical Consistency Validation
                          </span>
                          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-[11px]">
                            <div className="p-2 bg-white rounded border border-slate-200 flex items-center justify-between">
                              <span className="text-slate-500">Mathematical Parity:</span>
                              <span
                                className={`font-bold ${intel.financial_validation.is_valid !== false
                                    ? 'text-emerald-700'
                                    : 'text-rose-700'
                                  }`}
                              >
                                {intel.financial_validation.is_valid !== false ? 'VERIFIED_CONSISTENT' : 'DISCREPANCY_DETECTED'}
                              </span>
                            </div>
                            {intel.financial_validation.computed_patient_responsibility !== undefined && (
                              <div className="p-2 bg-white rounded border border-slate-200 flex items-center justify-between">
                                <span className="text-slate-500">Computed Patient Resp:</span>
                                <span className="font-bold text-slate-800 tabular-nums">
                                  ${Number(intel.financial_validation.computed_patient_responsibility).toFixed(2)}
                                </span>
                              </div>
                            )}
                          </div>
                        </div>
                      )}

                      {/* Extracted Entities Table */}
                      <div className="space-y-2">
                        <span className="font-bold text-slate-700 text-[11px] uppercase tracking-wide block">
                          Extracted Entities with Provenance Citations ({intel.extracted_entities.length})
                        </span>

                        {intel.extracted_entities.length === 0 ? (
                          <p className="text-[11px] text-slate-400 italic">No structured entities extracted.</p>
                        ) : (
                          <div className="overflow-x-auto border border-slate-200 rounded-lg">
                            <table className="w-full text-left text-xs whitespace-nowrap">
                              <thead className="bg-slate-50 text-slate-600 font-bold border-b border-slate-200 text-[10px] uppercase">
                                <tr>
                                  <th className="py-2 px-3">Field Name</th>
                                  <th className="py-2 px-3">Extracted Value</th>
                                  <th className="py-2 px-3 text-center">Confidence</th>
                                  <th className="py-2 px-3 text-center">Page #</th>
                                  <th className="py-2 px-3">Source Context Snippet</th>
                                </tr>
                              </thead>
                              <tbody className="divide-y divide-slate-100">
                                {intel.extracted_entities.map((entity, idx) => (
                                  <tr key={`${entity.field_name}-${idx}`} className="hover:bg-slate-50/70">
                                    <td className="py-2 px-3 font-semibold text-slate-700 font-mono text-[11px]">
                                      {entity.field_name}
                                    </td>
                                    <td className="py-2 px-3 font-bold text-slate-900">
                                      <div className="flex items-center gap-1.5">
                                        <span>{entity.extracted_value}</span>
                                        <button
                                          type="button"
                                          onClick={() => copyToClipboard(entity.extracted_value)}
                                          className="text-slate-400 hover:text-slate-600"
                                          title="Copy value"
                                        >
                                          <Copy className="w-3 h-3" />
                                        </button>
                                      </div>
                                    </td>
                                    <td className="py-2 px-3 text-center">
                                      <span
                                        className={`px-1.5 py-0.5 rounded text-[10px] font-bold ${Number(entity.confidence) >= 0.9
                                            ? 'bg-emerald-50 text-emerald-700'
                                            : Number(entity.confidence) >= 0.7
                                              ? 'bg-amber-50 text-amber-700'
                                              : 'bg-slate-100 text-slate-600'
                                          }`}
                                      >
                                        {Math.round(Number(entity.confidence) * 100)}%
                                      </span>
                                    </td>
                                    <td className="py-2 px-3 text-center font-mono text-slate-600">
                                      {entity.page_number}
                                    </td>
                                    <td className="py-2 px-3 text-[11px] text-slate-500 max-w-[280px] truncate" title={entity.source_context || ''}>
                                      {entity.source_context || 'Primary document text'}
                                    </td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
                        )}
                      </div>

                      {/* OCR Text Preview Snippet */}
                      {intel.ocr_preview && (
                        <div className="space-y-1.5">
                          <span className="font-bold text-slate-700 text-[11px] uppercase tracking-wide block">
                            OCR Text Preview Snippet (First 2 Pages)
                          </span>
                          <div className="p-3 bg-slate-900 text-slate-100 font-mono text-[11px] rounded-lg max-h-40 overflow-y-auto leading-relaxed whitespace-pre-wrap select-all">
                            {intel.ocr_preview}
                          </div>
                        </div>
                      )}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* 4. Document Version History Modal */}
      {versionDocId && (
        <div className="fixed inset-0 z-50 bg-slate-900/40 backdrop-blur-xs flex items-center justify-center p-4">
          <div className="bg-white rounded-xl shadow-xl max-w-lg w-full border border-slate-200 overflow-hidden space-y-4 p-5">
            <div className="flex items-center justify-between pb-3 border-b border-slate-100">
              <div className="flex items-center gap-2">
                <History className="w-4 h-4 text-portal-accent" />
                <h4 className="font-black text-slate-900 text-sm">Document Version History</h4>
              </div>
              <button
                type="button"
                onClick={() => setVersionDocId(null)}
                className="p-1 text-slate-400 hover:text-slate-600 rounded-lg hover:bg-slate-100"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <p className="text-[11px] text-slate-500">
              Document ID: <span className="font-mono text-slate-700">{versionDocId}</span>
            </p>

            {loadingVersions ? (
              <div className="p-6 text-center text-slate-500 flex items-center justify-center gap-2">
                <RefreshCw className="w-4 h-4 animate-spin text-portal-accent" />
                <span>Loading versions...</span>
              </div>
            ) : versionsError ? (
              <div role="alert" className="space-y-2 p-3 text-sm text-rose-800">
                <p>{versionsError}</p>
                <button type="button" className="font-semibold underline" onClick={() => void handleViewVersions(versionDocId)}>Retry version history</button>
              </div>
            ) : versions.length === 0 ? (
              <p className="text-xs text-slate-400 italic text-center py-4">No version history found.</p>
            ) : (
              <div className="divide-y divide-slate-100 border border-slate-200 rounded-lg overflow-hidden max-h-60 overflow-y-auto">
                {versions.map((ver) => (
                  <div key={ver.document_version_id} className="p-3 text-xs space-y-1 bg-white hover:bg-slate-50">
                    <div className="flex items-center justify-between">
                      <span className="font-bold text-slate-800">Version {ver.version_number}</span>
                      <span className="text-[10px] text-slate-400">{formatDate(ver.created_at)}</span>
                    </div>
                    <div className="flex items-center justify-between text-[11px] text-slate-500">
                      <span>Size: {formatBytes(ver.file_size_bytes)}</span>
                      <span className="font-mono text-[10px]" title={ver.content_sha256}>
                        Hash: {ver.content_sha256 ? `${ver.content_sha256.slice(0, 10)}...` : 'N/A'}
                      </span>
                    </div>
                    {ver.version_notes && (
                      <p className="text-[10px] text-slate-600 italic">Notes: {ver.version_notes}</p>
                    )}
                  </div>
                ))}
              </div>
            )}

            <div className="flex justify-end pt-2">
              <button
                type="button"
                onClick={() => setVersionDocId(null)}
                className="px-4 py-1.5 rounded-lg bg-slate-100 hover:bg-slate-200 text-slate-700 font-bold text-xs"
              >
                Close
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Copy notification toast */}
      {copiedValue && (
        <div className="fixed bottom-4 right-4 z-50 bg-slate-900 text-white px-3 py-1.5 rounded-lg text-xs font-semibold shadow-lg animate-fade-in">
          Copied to clipboard!
        </div>
      )}
    </div>
  );
}
