/** 工作台页面状态：标题、动作、数据都必须属于当前正在办理的模块。
 *
 * 路由 `/:moduleKey` 会复用同一个 WorkbenchView 实例，模块切换只改变
 * `moduleKey`。如果元数据和列表不在切换时重置，表头、行内动作和所选记录
 * 就会停在上一个模块上（例如从水质检测切到预警事件后仍显示“记录检测”）。
 */
import { computed, ref, watch, type Ref } from 'vue'

import { listEntries, moduleMeta } from '@/api/backend-service'
import type { EntryRow, ModuleMeta } from '@/data/types'

export type WorkbenchState = {
  meta: Ref<ModuleMeta>
  rows: Ref<EntryRow[]>
  total: Ref<number>
  errorMessage: Ref<string>
  filters: Ref<Record<string, string>>
  stats: Ref<{ label: string; value: number }[]>
  statusSummary: Ref<{ status: string; count: number }[]>
  filterFields: Ref<string[]>
  reload: () => Promise<void>
  resetFilters: () => void
}

export function createWorkbenchState(
  moduleKey: Ref<string>,
  fetchRows: typeof listEntries = listEntries,
  metaFor: (key: string) => ModuleMeta = moduleMeta,
): WorkbenchState {
  const meta = ref(metaFor(moduleKey.value))
  const rows = ref<EntryRow[]>([])
  const total = ref(0)
  const errorMessage = ref('')
  const filters = ref<Record<string, string>>({})
  // 用于丢弃切换模块后才返回的旧响应。
  const loadToken = ref(0)

  const filterFields = computed(() => meta.value.fields.slice(0, 3))
  const stats = computed(() => {
    const current = meta.value
    return [
      { label: current.metrics[0], value: total.value },
      {
        label: current.metrics[1],
        value: rows.value.filter((row) => row.status === current.statuses[1]).length,
      },
      {
        label: current.metrics[2],
        value: rows.value.filter(
          (row) => row.status === current.statuses[current.statuses.length - 1],
        ).length,
      },
    ]
  })
  const statusSummary = computed(() =>
    meta.value.statuses.map((status) => ({
      status,
      count: rows.value.filter((row) => String(row.status) === status).length,
    })),
  )

  async function reload() {
    const requestedKey = meta.value.key
    const token = ++loadToken.value
    errorMessage.value = ''
    try {
      const payload = await fetchRows(requestedKey, filters.value)
      // 只接受当前模块、当前这次请求的响应。
      if (token !== loadToken.value || requestedKey !== meta.value.key) return
      rows.value = payload.items
      total.value = payload.total
    } catch (error) {
      if (token !== loadToken.value || requestedKey !== meta.value.key) return
      rows.value = []
      total.value = 0
      errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
    }
  }

  function resetFilters() {
    filters.value = {}
    void reload()
  }

  watch(
    moduleKey,
    (next) => {
      // 切页：先整体重置，再按新模块加载；旧模块的数据和选中项一概不留。
      meta.value = metaFor(next)
      rows.value = []
      total.value = 0
      errorMessage.value = ''
      filters.value = {}
      void reload()
    },
    { immediate: true },
  )

  return { meta, rows, total, errorMessage, filters, stats, statusSummary, filterFields, reload, resetFilters }
}
