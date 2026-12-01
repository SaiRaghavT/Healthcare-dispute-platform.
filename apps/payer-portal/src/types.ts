export type Dispute = {
  id: string; reference: string; claim_number: string; provider: string; payer: string; service_date: string
  billed_amount: number; paid_amount: number; disputed_amount: number; qpa: number | null; status: string
  eligibility_status: string; priority: string; analyst: string; deadline: string | null; demo_data: boolean
}
export type Page = { items: Dispute[]; total: number; page: number; page_size: number }
export type Summary = { total_disputes: number; open_disputes: number; pending_eligibility_review: number; open_negotiations: number; total_disputed_amount: number; estimated_financial_exposure: number; status_distribution: {status:string;count:number;disputed_amount:number}[] }
