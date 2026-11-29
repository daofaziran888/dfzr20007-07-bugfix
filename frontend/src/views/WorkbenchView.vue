<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-for="action in meta.actions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="runAction(action, row)"
            >
              {{ action }}
            </button>
            <span v-if="pendingReason(row)" class="pending-hint" :data-testid="`pending-${row.id}`">
              {{ pendingReason(row) }}
            </span>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table>

    <p v-if="receiptNotice" class="receipt-notice" data-testid="receipt-notice">
      {{ receiptNotice }}
    </p>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" required />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'

import {
  createEntry,
  downloadEntries,
  runAction as applyAction,
} from '@/api/backend-service'
import type { ActionOptions } from '@/api/backend-service'
import type { EntryRow } from '@/data/types'
import { createWorkbenchState } from '@/domain/workbench'

const props = defineProps<{ moduleKey: string }>()

// 元数据、列表和统计都随路由参数变化重建，切页后表头、动作和所选记录
// 必须同属正在办理的模块。状态逻辑抽到 composable，便于单测。
const moduleKey = computed(() => props.moduleKey)
const {
  meta, rows, total, errorMessage, filters, stats, statusSummary, filterFields, reload, resetFilters,
} = createWorkbenchState(moduleKey)

const receiptNotice = ref('')
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})

// 本次动作的幂等键按「模块/记录/动作」保存在内存里，同一页内重试沿用同一个键；
// 后端按请求号取回原回执，跨页也不会让同一笔业务再生效一次。
const requestKeys = reactive<Record<string, string>>({})

function keyFor(moduleKeyValue: string, id: number, action: string): string {
  const slot = `${moduleKeyValue}/${id}/${action}`
  if (!requestKeys[slot]) {
    requestKeys[slot] = `${moduleKeyValue}-${id}-${action}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
  }
  return requestKeys[slot]
}

/**
 * 模块自带的动作集就是该模块唯一可执行的动作。这里不做跨模块拼接，
 * 保证切页后行内按钮只来自当前工作台，不会残留上一个模块的动作。
 */
function pendingReason(row: EntryRow): string {
  if (meta.value.key !== 'alert_event') return ''
  const reason = row._pending_reason
  return typeof reason === 'string' ? reason : ''
}

// 切页时清掉上一个模块的临时提示与弹窗，避免残留。
watch(
  () => props.moduleKey,
  () => {
    receiptNotice.value = ''
    showCreate.value = false
    creating.value = false
    createValues.value = {}
  },
)

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.value.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(meta.value.fields.map((field) => [field, '']))
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(meta.value.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

async function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  receiptNotice.value = ''
  const current = meta.value
  const id = Number(row.id)
  const options: ActionOptions = { requestKey: keyFor(current.key, id, action) }
  try {
    const result = await applyAction(current.key, id, action, options)
    // 页面已经切走时，丢弃迟到的结果，不要覆盖新页面的表头与提示。
    if (current.key !== meta.value.key) return
    if (!result.ok) {
      errorMessage.value = result.pending_reason || result.message
      // 待办原因已由后端登记，刷新后仍会出现在对应行上。
      await reload()
      return
    }
    if (result.receipt) {
      receiptNotice.value = `${result.message}（回执 ${result.receipt.receipt_no}）`
    }
    await reload()
  } catch (error) {
    if (current.key !== meta.value.key) return
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}
</script>

<style scoped>
.pending-hint { color: #b45309; font-size: 12px; margin-left: 6px; }
.receipt-notice { color: #166534; font-size: 12px; margin: 8px 0 0; }
</style>
