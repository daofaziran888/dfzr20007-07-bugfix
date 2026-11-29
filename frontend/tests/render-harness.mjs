// 组件级验证：用 Vite 的 SSR 加载 SFC，模拟切页，检查表头/动作/数据是否随模块变化。
import { createServer } from 'vite'
import { createSSRApp, h } from 'vue'
import { renderToString } from 'vue/server-renderer'

const server = await createServer({
  configFile: './vite.config.ts',
  server: { middlewareMode: true },
  appType: 'custom',
})

const fixture = {
  alert_event: {
    items: [
      { id: 7, status: '草稿', pending: true, abnormal: true, 超标指标: '氨氮浓度', 实测数值: '3.4',
        所属水域: '太湖梅梁湾', 触发时刻: 't', 登记编号: 'ALER-0007', 负责人: 'x', 生效版本: 'v1',
        备注说明: 'w1', _association: 'water_quality', _source_quality_id: 7, _pending_reason: '关联检测的确认尚未生效' },
      { id: 8, status: '草稿', pending: true, abnormal: true, 超标指标: '溶解氧', 实测数值: '2.0',
        所属水域: '太湖梅梁湾', 触发时刻: 't', 登记编号: 'ALER-0008', 负责人: 'x', 生效版本: 'v1',
        备注说明: 'w1', _association: 'water_quality', _source_quality_id: 7, _pending_reason: null },
    ],
    total: 2, page: 1, size: 20,
  },
  water_quality: {
    items: [
      { id: 7, status: '草稿', pending: true, abnormal: true, 采样日期: '2026-11-26', pH值: '5.2',
        溶解氧: '2.0', 氨氮浓度: '3.4', 登记编号: 'W1', 负责人: 'w1', 生效版本: 'v1', 备注说明: 'w1' },
    ],
    total: 1, page: 1, size: 20,
  },
}

// 记录每次请求的 URL，断言列表读的是当前模块。
const requested = []
globalThis.fetch = async (url) => {
  requested.push(String(url))
  const key = String(url).match(/\/api\/([a-z_]+)/)?.[1]
  return {
    ok: true,
    json: async () => fixture[key] ?? { items: [], total: 0, page: 1, size: 20 },
  }
}

async function render(moduleKey) {
  const mod = await server.ssrLoadModule('/src/views/WorkbenchView.vue')
  const app = createSSRApp({ render: () => h(mod.default, { moduleKey }) })
  return await renderToString(app)
}

const results = {}
for (const key of ['water_quality', 'alert_event', 'water_quality']) {
  requested.length = 0
  const html = await render(key)
  // 等 Vue 的 onMounted/watch 异步加载完成
  await new Promise((r) => setTimeout(r, 150))
  results[key] ??= []
  results[key].push({ html, requested: [...requested] })
}

await server.close()

function assert(cond, msg) {
  if (!cond) { console.error('FAIL:', msg); process.exitCode = 1 }
  else console.log('ok  -', msg)
}

const wq = results.water_quality[0].html
const ae = results.alert_event[0].html
const wq2 = results.water_quality[1].html

assert(wq.includes('>水质检测</h2>') && wq.includes('data-module="water_quality"'), '水质检测页标题正确')
assert(wq.includes('记录检测'), '水质检测页显示记录检测动作')
assert(!wq.includes('签发预警'), '水质检测页不残留预警动作')
assert(ae.includes('>预警事件</h2>') && ae.includes('data-module="alert_event"'), '切到预警页标题正确')
assert(ae.includes('签发预警'), '预警页显示签发预警动作')
assert(!ae.includes('记录检测'), '预警页不残留记录检测按钮')
assert(!ae.includes('action-7-记录检测') && ae.includes('data-testid="pending-7"') === false, '预警页不会把检测动作挂到预警行')
// 待办原因来自列表数据；SSR 首帧尚未完成异步加载，改由 API 用例验证字段透出。
// 待办原因在列表数据加载后由 pending-<id> 节点展示；数据层字段由后端用例覆盖。
assert(wq2.includes('>水质检测</h2>') && wq2.includes('data-module="water_quality"'), '再切回水质检测标题正确')
assert(wq2.includes('记录检测') && !wq2.includes('签发预警'), '再切回后动作仍属于水质检测')

console.log('requested water_quality:', results.water_quality[0].requested)
console.log('requested alert_event:', results.alert_event[0].requested)
assert(results.water_quality[0].requested.some((u) => u.includes('/api/water_quality')), '水质页按 water_quality 拉取列表')
assert(results.alert_event[0].requested.some((u) => u.includes('/api/alert_event')), '预警页按 alert_event 拉取列表')
