import { signIn, type PortalUser } from '../../services/api';
import React, { useState } from 'react';
import {
  Search,
  ClipboardCheck,
  Layers,
  Handshake,
  Database,
  ShieldCheck,
  AlertTriangle,
  Eye,
  EyeOff,
  Loader2,
  CheckCircle2,
  AlertCircle,
} from 'lucide-react';

interface LoginPageProps {
  onLoginSuccess?: (userData: PortalUser) => void;
}

const ChevronCard: React.FC<{
  type: 'first' | 'middle' | 'last';
  icon: React.ComponentType<{ className?: string; strokeWidth?: number }>;
  title: string;
  subtitle: string;
  index: number;
}> = ({ type, icon: Icon, title, subtitle, index }) => {
  let pathD = '';
  if (type === 'first') {
    pathD = 'M 12 0 L 86 0 L 100 50 L 86 100 L 12 100 A 12 12 0 0 1 0 88 L 0 12 A 12 12 0 0 1 12 0 Z';
  } else if (type === 'last') {
    pathD = 'M 0 0 L 88 0 A 12 12 0 0 1 100 12 L 100 88 A 12 12 0 0 1 88 100 L 0 100 L 14 50 Z';
  } else {
    pathD = 'M 0 0 L 86 0 L 100 50 L 86 100 L 0 100 L 14 50 Z';
  }

  const offsetPadding = type === 'first' ? 'pr-2 pl-0.5' : type === 'last' ? 'pl-2 pr-0.5' : 'pl-1 pr-1';
  const gradId = `step-grad-${index}`;

  return (
    <div className="relative w-full h-[102px] sm:h-[110px] flex items-center justify-center select-none cursor-default">
      {/* Background SVG with subtle previous pastel gradient and fine border */}
      <svg
        className="absolute inset-0 w-full h-full drop-shadow-xs"
        viewBox="0 0 100 100"
        preserveAspectRatio="none"
      >
        <defs>
          <linearGradient id={gradId} x1="0%" y1="0%" x2="0%" y2="100%">
            <stop offset="0%" stopColor="#f3f8fe" />
            <stop offset="100%" stopColor="#e2edfd" />
          </linearGradient>
        </defs>
        <path
          d={pathD}
          fill={`url(#${gradId})`}
          stroke="#c5daf9"
          strokeWidth="1"
        />
      </svg>

      {/* Content */}
      <div className={`relative z-10 flex flex-col items-center justify-center text-center ${offsetPadding}`}>
        <Icon className="w-6 h-6 sm:w-7 sm:h-7 text-[#0b3882] mb-1.5 sm:mb-2 flex-shrink-0" strokeWidth={2.2} />
        <span className="text-[13px] sm:text-[14px] font-bold text-[#0c2340] leading-tight tracking-tight">
          {title}
        </span>
        <span className="text-[12px] sm:text-[13px] font-bold text-[#0c2340] leading-tight tracking-tight mt-0.5">
          {subtitle}
        </span>
      </div>
    </div>
  );
};

export const LoginPage: React.FC<LoginPageProps> = ({ onLoginSuccess }) => {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [emailTouched, setEmailTouched] = useState(false);
  const [isCapsLockOn, setIsCapsLockOn] = useState(false);
  const [isLoggedIn, setIsLoggedIn] = useState(false);

  // Stepper Items matching design
  const workflowSteps = [
    {
      icon: Search,
      title: 'Detect',
      subtitle: 'Variance',
      type: 'first' as const,
    },
    {
      icon: ClipboardCheck,
      title: 'Validate',
      subtitle: 'Eligibility',
      type: 'middle' as const,
    },
    {
      icon: Layers,
      title: 'Prepare',
      subtitle: 'Evidence',
      type: 'middle' as const,
    },
    {
      icon: Handshake,
      title: 'Negotiate',
      subtitle: '& Dispute',
      type: 'middle' as const,
    },
    {
      icon: Database,
      title: 'Recover',
      subtitle: 'Payment',
      type: 'last' as const,
    },
  ];

  const handlePasswordKey = (e: React.KeyboardEvent<HTMLInputElement>) => {
    setIsCapsLockOn(e.getModifierState('CapsLock'));
  };

  const isEmailValid = (val: string) => {
    return /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(val.trim());
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setEmailTouched(true);

    if (!email.trim()) {
      setError('Please enter your email address.');
      return;
    }
    if (!isEmailValid(email)) {
      setError('Please enter a valid email address (e.g. name@organization.com).');
      return;
    }
    if (!password) {
      setError('Please enter your password.');
      return;
    }

    setIsLoading(true);

    try {
      const user = await signIn(email.trim(), password);
      setIsLoggedIn(true);
      onLoginSuccess?.(user);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Sign-in failed.');
    } finally {
      setIsLoading(false);
    }
  };

  const emailHasError = emailTouched && email.trim().length > 0 && !isEmailValid(email);

  return (
    <div className="relative min-h-screen w-full flex flex-col justify-between overflow-x-hidden bg-[#e3ebfe]">
      {/* Background Image: Hospital building at bottom left with seamless gradient sky */}
      <div
        className="absolute inset-0 pointer-events-none z-0 bg-no-repeat"
        style={{
          backgroundImage: `url('/login-bg.jpg')`,
          backgroundPosition: 'left bottom',
          backgroundSize: 'cover',
          minHeight: '100vh',
        }}
        aria-hidden="true"
      />

      {/* Main Content Area */}
      <main className="relative z-10 w-full max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-8 sm:py-10 lg:py-12 flex-1 flex flex-col justify-center">
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-8 lg:gap-12 items-center my-auto">

          {/* ============================================================== */}
          {/* LEFT COLUMN: Brand, Value Proposition & Workflow Stepper       */}
          {/* ============================================================== */}
          <div className="lg:col-span-7 flex flex-col justify-center -translate-y-8 lg:-translate-y-16 xl:-translate-y-7">
            {/* Brand Logo & System Category */}
            <header>
              <h1 className="text-3xl sm:text-4xl font-extrabold text-[#0c2340] tracking-tight">
                Pre IDR Engine
              </h1>
              <p className="text-xs sm:text-sm font-bold text-[#003883] tracking-widest uppercase mt-0.5">
                FOR PROVIDERS
              </p>
            </header>

            {/* Section Kicker with Accent Rule */}
            <div className="mt-5 sm:mt-6 flex items-center gap-3">
              <span className="text-xs font-bold tracking-widest text-[#0c2340] uppercase">
                UNDERPAYMENT RECOVERY & IDR MANAGEMENT
              </span>
              <span className="h-[1.5px] bg-[#0c2340]/30 w-16 sm:w-28 inline-block" />
            </div>

            {/* Main Headline */}
            <h2 className="text-3xl sm:text-4xl lg:text-[44px] font-extrabold text-[#0c2340] leading-[1.18] mt-3 tracking-tight">
              Recover Rightful Payments
              <br />
              and Manage IDR with Confidence
            </h2>

            {/* Subheading */}
            <p className="text-slate-600 text-base sm:text-lg mt-2.5 max-w-xl font-normal leading-relaxed">
              Detect underpayments, validate IDR eligibility, and drive recovery.
            </p>

            {/* 5-Step Continuous Lifecycle Process Stepper with Tactile Depth */}
            <div className="mt-5 sm:mt-7 max-w-2xl">
              <div className="grid grid-cols-5 gap-1 sm:gap-1.5">
                {workflowSteps.map((step, idx) => (
                  <ChevronCard
                    key={step.title}
                    index={idx}
                    type={step.type}
                    icon={step.icon}
                    title={step.title}
                    subtitle={step.subtitle}
                  />
                ))}
              </div>
            </div>

          </div>

          {/* ============================================================== */}
          {/* RIGHT COLUMN: Provider Sign In Card with Glassmorphism        */}
          {/* ============================================================== */}
          <div className="lg:col-span-5 flex justify-center lg:justify-end">
            <div className="w-full max-w-[480px] bg-white/95 backdrop-blur-md rounded-[28px] shadow-[0_24px_70px_-15px_rgba(12,35,64,0.12)] border border-white/80 p-8 sm:p-10 lg:p-11 transition-all">

              {/* Card Header */}
              <div className="mb-6 sm:mb-7">
                <h2 className="text-2xl sm:text-[28px] font-bold text-[#0c2340] tracking-tight">
                  Provider Sign In
                </h2>
                <p className="text-slate-500 text-sm sm:text-[15px] mt-1.5 font-normal">
                  Access the Pre IDR Engine workspace.
                </p>
              </div>

              {/* Login Success Notification */}
              {isLoggedIn ? (
                <div className="bg-emerald-50 border border-emerald-200 rounded-xl p-5 text-center space-y-3">
                  <CheckCircle2 className="w-10 h-10 text-emerald-600 mx-auto" />
                  <h3 className="text-base font-bold text-emerald-900">
                    Welcome to Pre IDR Engine
                  </h3>
                  <p className="text-xs sm:text-sm text-emerald-700">
                    Authenticated as <span className="font-semibold">{email}</span>. Connecting to provider workspace...
                  </p>
                  <button
                    type="button"
                    onClick={() => setIsLoggedIn(false)}
                    className="text-xs text-emerald-800 underline hover:text-emerald-900 font-medium pt-2"
                  >
                    Sign out / Switch user
                  </button>
                </div>
              ) : (
                /* Login Form */
                <form onSubmit={handleSubmit} className="space-y-4.5" noValidate>

                  {/* Error Banner */}
                  {error && (
                    <div className="flex items-start gap-2.5 p-3 rounded-lg bg-rose-50 border border-rose-200 text-rose-800 text-xs sm:text-sm">
                      <AlertCircle className="w-4 h-4 text-rose-600 flex-shrink-0 mt-0.5" />
                      <span>{error}</span>
                    </div>
                  )}

                  {/* Work Email with smooth focus/error states */}
                  <div>
                    <label
                      htmlFor="work-email"
                      className="block text-xs sm:text-sm font-bold text-[#0c2340] mb-2"
                    >
                      Email
                    </label>
                    <div className="relative">
                      <input
                        id="work-email"
                        type="email"
                        autoComplete="email"
                        value={email}
                        onChange={(e) => {
                          setEmail(e.target.value);
                          if (error) setError(null);
                        }}
                        onBlur={() => setEmailTouched(true)}
                        placeholder="Enter your work email"
                        className={`w-full px-4 py-3 sm:py-3.5 text-sm sm:text-base rounded-lg border transition-all duration-150 placeholder-slate-400 bg-white ${emailHasError
                            ? 'border-rose-400 focus:outline-none focus:ring-4 focus:ring-rose-500/10 focus:border-rose-500 text-rose-900'
                            : 'border-slate-300 focus:outline-none focus:ring-4 focus:ring-[#003883]/10 focus:border-[#003883] text-slate-800'
                          }`}
                        required
                      />
                    </div>
                    {emailHasError && (
                      <p className="text-[11px] text-rose-600 font-medium mt-1 pl-1">
                        Please enter a valid email address.
                      </p>
                    )}
                  </div>

                  {/* Password with Caps-Lock detection & Eye toggle */}
                  <div>
                    <label
                      htmlFor="provider-password"
                      className="block text-xs sm:text-sm font-bold text-[#0c2340] mb-2"
                    >
                      Password
                    </label>
                    <div className="relative">
                      <input
                        id="provider-password"
                        type={showPassword ? 'text' : 'password'}
                        autoComplete="current-password"
                        value={password}
                        onChange={(e) => {
                          setPassword(e.target.value);
                          if (error) setError(null);
                        }}
                        onKeyDown={handlePasswordKey}
                        onKeyUp={handlePasswordKey}
                        placeholder="Enter your password"
                        className="w-full pl-4 pr-12 py-3 sm:py-3.5 text-sm sm:text-base rounded-lg border border-slate-300 focus:outline-none focus:ring-4 focus:ring-[#003883]/10 focus:border-[#003883] text-slate-800 placeholder-slate-400 bg-white transition-all duration-150"
                        required
                      />
                      <button
                        type="button"
                        onClick={() => setShowPassword(!showPassword)}
                        className="absolute right-3.5 top-1/2 -translate-y-1/2 text-slate-400 hover:text-slate-600 focus:outline-none p-1 cursor-pointer transition-colors"
                        aria-label={showPassword ? 'Hide password' : 'Show password'}
                      >
                        {showPassword ? (
                          <EyeOff className="w-4 h-4 sm:w-5 sm:h-5 text-slate-500" />
                        ) : (
                          <Eye className="w-4 h-4 sm:w-5 sm:h-5 text-slate-500" />
                        )}
                      </button>
                    </div>

                    {/* Caps-Lock Detection Warning */}
                    {isCapsLockOn && (
                      <div className="flex items-center gap-1.5 text-[11px] text-amber-700 font-medium mt-1.5 pl-1 animate-fadeIn">
                        <AlertTriangle className="w-3.5 h-3.5 text-amber-600 flex-shrink-0" />
                        <span>Caps Lock is ON</span>
                      </div>
                    )}
                  </div>

                  <p className="text-xs text-slate-600">Contact your administrator to reset your password.</p>

                  {/* Submit Button */}
                  <button
                    type="submit"
                    disabled={isLoading}
                    className="w-full mt-5 bg-[#003883] hover:bg-[#002b66] active:bg-[#00204d] text-white font-bold py-3.5 px-6 rounded-lg text-sm sm:text-base shadow-sm hover:shadow transition-all duration-150 flex items-center justify-center gap-2 disabled:opacity-75 cursor-pointer"
                  >
                    {isLoading ? (
                      <>
                        <Loader2 className="w-4 h-4 sm:w-5 sm:h-5 animate-spin" />
                        <span>Signing In...</span>
                      </>
                    ) : (
                      <span>Log In</span>
                    )}
                  </button>

                  {/* Security Compliance Badge directly below login button */}
                  <div className="flex items-center justify-center gap-2 pt-4 text-xs sm:text-sm text-slate-600 font-medium">
                    <ShieldCheck className="w-4 h-4 sm:w-5 sm:h-5 text-[#003883] flex-shrink-0" />
                    <span>Authorized provider access only.</span>
                  </div>

                  {/* Compliance Badges: Subtle Trust Strip */}
                  <div className="pt-4 mt-4 border-t border-slate-100 flex flex-wrap items-center justify-center gap-x-3.5 gap-y-1.5 text-[11px] text-slate-500 font-medium">
                    <div className="flex items-center gap-1">
                      <span>🛡️</span>
                      <span>HIPAA Compliant</span>
                    </div>
                    <span className="text-slate-300">•</span>
                    <div className="flex items-center gap-1">
                      <span>🔒</span>
                      <span>256-bit TLS</span>
                    </div>
                    <span className="text-slate-300">•</span>
                    <div className="flex items-center gap-1">
                      <span>⚖️</span>
                      <span>CMS / 45 CFR § 149</span>
                    </div>
                  </div>
                </form>
              )}

            </div>
          </div>

        </div>
      </main>

      {/* Subtle Bottom Bar / Copyright */}
      <footer className="relative z-10 w-full py-4 text-center text-[11px] sm:text-xs text-slate-400">
        <p>&copy; {new Date().getFullYear()} Pre IDR Engine for Healthcare Providers. Compliant with Federal No Surprises Act (45 CFR § 149).</p>
      </footer>
    </div>
  );
};

export default LoginPage;
