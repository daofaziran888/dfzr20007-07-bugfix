// 单元验证工作台状态：切页后标题、动作、数据都必须来自当前模块，
// 且迟到的旧模块响应不能覆盖新页面。使用真实 Vue 响应式与 watch。
import { effectScope, nextTick, ref } from 'vue'
import { createServer } from 'vite'

const server = await createServer({
  configFile: './vite.config.ts',
  server: { middlewareMode: true },
  appType: 'custom',
})

const { createWorkbenchState } = await server.ssrLoadModule('/src/domain/workbench.ts')
const { moduleMeta } = await server.ssrLoadModule('/src/data/modules.ts')

let failures = 0
function assert(cond, msg) {
  if (cond) console.log('ok  -', msg)
  else { failures += 1; console.error('FAIL:', msg) }
}

const calls = []
function makeFetcher(delayByKey = {}) {
  return async (key) => {
    calls.push(key)
    const delay = delayByKey[key] ?? 0
    if (delay) await new Promise((r) => setTimeout(r, delay))
    return {
      items: [{ id: key === 'water_quality' ? 1 : 2, status: '草稿', pending: true, abnormal: false, __from: key }],
      total: 1, page: 1, size: 20,
    }
  }
}

// 1. 切页重置与重新拉取
{
  const key = ref('water_quality')
  const scope = effectScope()
  const state = scope.run(() => createWorkbenchState(key, makeFetcher(), moduleMeta))
  await nextTick(); await Promise.resolve()
  await new Promise((r) => setTimeout(r, 10))
  assert(state.meta.value.key === 'water_quality', '初始模块为水质检测')
  assert(state.meta.value.actions.includes('记录检测'), '水质检测可执行记录检测')
  assert(state.rows.value[0].__from === 'water_quality', '列表来自水质检测')

  key.value = 'alert_event'
  await nextTick(); await Promise.resolve()
  await new Promise((r) => setTimeout(r, 10))
  assert(state.meta.value.key === 'alert_event', '切页后表头为预警事件')
  assert(state.meta.value.actions.includes('签发预警'), '切页后可执行签发预警')
  assert(!state.meta.value.actions.includes('记录检测'), '切页后不含记录检测动作')
  assert(state.rows.value[0].__from === 'alert_event', '切页后列表来自预警事件')
  scope.stop()
}

// 2. 迟到的旧模块响应不能覆盖新页面
{
  calls.length = 0
  const key = ref('water_quality')
  const scope = effectScope()
  // 水质检测响应慢，预警事件响应快
  const state = scope.run(() => createWorkbenchState(key, makeFetcher({ water_quality: 60, alert_event: 5 }), moduleMeta))
  await nextTick()
  // 立刻切到预警页，此时水质请求仍在飞行
  key.value = 'alert_event'
  await nextTick()
  await new Promise((r) => setTimeout(r, 100))
  assert(state.meta.value.key === 'alert_event', '竞态后表头仍是预警事件')
  assert(state.rows.value[0].__from === 'alert_event', '迟到的水质响应没有覆盖预警列表')
  scope.stop()
}

await server.close()
if (failures) { console.error(`\n${failures} failure(s)`); process.exitCode = 1 }
else console.log('\nALL WORKBENCH STATE TESTS PASSED')
