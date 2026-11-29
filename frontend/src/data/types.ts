/** 纯前端数据层的公共类型：与全栈版后端返回的结构保持一致，换回后端时页面不用改。 */

export type EntryRow = {
  id: number
  status: string
  pending: boolean
  abnormal: boolean
  /** 后端补出的只读关联字段，例如 `_source_quality_id`、`_association`、`_pending_reason`。 */
  [field: string]: string | number | boolean | null | undefined
}

export type ModuleMeta = {
  key: string
  name: string
  entity: string
  desc: string
  fields: string[]
  statuses: string[]
  actions: string[]
  actionTargets: Record<string, string>
  metrics: string[]
}

export type PageResult = {
  items: EntryRow[]
  total: number
  page: number
  size: number
}

export type Receipt = {
  receipt_no: string
  module: string
  entry_id: number
  registration: string
  action: string
  status: string
  request_id?: string | null
  issued_at: string
  [field: string]: unknown
}

export type ActionResult = {
  ok: boolean
  message: string
  entry?: EntryRow | null
  receipt?: Receipt | null
  qualification?: Record<string, unknown> | null
  pending_reason?: string | null
  blocked?: boolean
  duplicate?: boolean
}

export type ConfirmationStatus = {
  quality_id: number
  registration: string
  request_id?: string | null
  effective: boolean
  state: 'effective' | 'not_effective'
  state_text: string
  receipt?: Receipt | null
  status: string
  unknown?: boolean
}

export type ReviewRound = {
  quality_id: number
  round: number
  state: string
  linked_alert_ids: number[]
  reviewed_indicators: Record<string, { alert_id: number; receipt_no: string; at: string }>
  outstanding: string[]
  closed_by_alert_id?: number | null
  closed_by_receipt?: string | null
}

export type OverviewResult = {
  cards: { label: string; value: number }[]
  modules: { name: string; created: number; pending: number; abnormal: number }[]
}
