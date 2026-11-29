import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type {
  ActionResult,
  ConfirmationStatus,
  EntryRow,
  OverviewResult,
  PageResult,
  Receipt,
  ReviewRound,
} from '@/data/types'

export { moduleMeta }

/** 一次动作附带的业务参数。 */
export type ActionOptions = {
  /** 幂等键：跨页、断线重试时沿用同一个值即可取回原回执。 */
  requestKey?: string
  /** 提交方出示的现场原件副本（实验室 / 站点）。 */
  copy?: string
  /** 提交岗位，例如“预警岗”。 */
  role?: string
  /** 现场仪器签发的带站号原件。 */
  signedOriginal?: {
    stationNo: string
    originalNo: string
    signature?: string
  }
}

function actionBody(action: string, options: ActionOptions = {}): Record<string, unknown> {
  const body: Record<string, unknown> = { action }
  if (options.requestKey) body.requestId = options.requestKey
  if (options.copy) body.copy = options.copy
  if (options.role) body.role = options.role
  if (options.signedOriginal) body.signedOriginal = options.signedOriginal
  return body
}

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}?${query}`)
  if (!response.ok) throw new Error('业务数据读取失败')
  return await response.json()
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
): Promise<ActionResult> {
  const response = await request(`/api/${key}`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function runAction(
  key: string,
  id: number,
  action: string,
  options: ActionOptions = {},
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify(actionBody(action, options)),
  })
  return await response.json()
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}/export?${query}`)
  if (!response.ok) throw new Error('业务数据导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${key}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function loadOverview(): Promise<OverviewResult> {
  const response = await request('/api/overview')
  if (!response.ok) throw new Error('运营概览读取失败')
  return await response.json()
}

// ------------------------------------------------------------
// 跨页业务：水质检测 ↔ 预警事件
// ------------------------------------------------------------

export async function checkQualityThreshold(qualityRef: string | number): Promise<{
  quality_id: number
  quality_registration: string
  associated_alert_ids: number[]
}> {
  const response = await request(`/api/biz/check-quality-threshold/${qualityRef}`, { method: 'POST' })
  if (!response.ok) throw new Error('检测试算失败')
  return await response.json()
}

export async function loadConfirmation(
  qualityRef: string | number,
  requestKey?: string,
): Promise<ConfirmationStatus> {
  const query = requestKey ? `?request_id=${encodeURIComponent(requestKey)}` : ''
  const response = await request(`/api/biz/quality/${qualityRef}/confirmation${query}`)
  if (!response.ok) throw new Error('原确认核对失败')
  return await response.json()
}

export async function loadReview(qualityRef: string | number): Promise<ReviewRound> {
  const response = await request(`/api/biz/quality/${qualityRef}/review`)
  if (!response.ok) throw new Error('异常复核读取失败')
  return await response.json()
}

export async function loadQualityAlerts(qualityRef: string | number): Promise<{
  quality_id: number
  alerts: EntryRow[]
  total: number
}> {
  const response = await request(`/api/biz/quality/${qualityRef}/alerts`)
  if (!response.ok) throw new Error('关联预警读取失败')
  return await response.json()
}

export async function loadIssuanceReceipt(qualityRef: string | number): Promise<{
  quality_id: number
  receipt: Receipt | null
}> {
  const response = await request(`/api/biz/quality/${qualityRef}/issuance-receipt`)
  if (!response.ok) throw new Error('预警办理回执读取失败')
  return await response.json()
}

export async function loadAssociation(alertId: number | string): Promise<{
  alert_id: number
  associated: boolean
  quality_id: number | null
  pending_reason?: string | null
  receipt?: Receipt | null
}> {
  const response = await request(`/api/biz/alerts/${alertId}/association`)
  if (!response.ok) throw new Error('预警关联读取失败')
  return await response.json()
}
