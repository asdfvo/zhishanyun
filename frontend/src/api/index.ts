/**
 * API 层：所有跟后端通信的代码集中在这里。
 *
 * 为什么不让组件里直接写 axios：
 * 1. 请求头、错误处理、响应解包这些重复逻辑只写一次
 * 2. 接口路径集中管理，后端改了路径只改这一个文件
 * 3. 组件里只剩 `const data = await api.getHealthAnalysis(id)`，
 *    读代码的人一眼能看出这行在要什么数据，而不是在读一串 URL
 */
import axios from 'axios'

// ============================================================
// 类型定义（和后端 schemas.py 一一对应）
// ============================================================

export interface UserInfo {
  id: number
  username: string
  gender: string | null
  age: number | null
  height_cm: number | null
  weight_kg: number | null
  health_goals: string[] | null
  bmi: number | null
}

export interface RiskFlag {
  key: string
  label: string
  value: any
  level: 'normal' | 'warn' | 'danger'
  desc: string
  advice?: string
}

export interface HealthAnalysis {
  bmi: number | null
  bmi_level: string | null
  bmr: number | null
  tdee: number | null
  target_calories: number | null
  risk_level: 'low' | 'medium' | 'high'
  risk_flags: RiskFlag[]
  nutrition_targets: Record<string, number>
  forbidden_foods: string[]
  need_medical_advice: boolean
}

export interface MealItem {
  meal_type: string
  name: string
  dishes: string[]
  calories: number
  protein_g: number
  fat_g: number
  carbs_g: number
  sodium_mg: number
  cooking_minutes: number
  tips: string
}

export interface DayPlan {
  day: number
  weekday: string
  meals: MealItem[]
  total_calories: number
  note: string
}

export interface PlanSummary {
  passed: boolean
  issues: string[]
  risk_level: string
  medical_alert: string | null
  model_used: string
  retry_count: number
  avg_calories?: number
  avg_protein?: number
  avg_sodium?: number
  target_calories?: number
  target_sodium?: number
  target_protein?: number
  calorie_hit_days?: number
}

export interface TraceItem {
  node: string
  ms: number
  info: string
}

export interface MealPlanResult {
  plan_id: number
  plan_name: string
  days: DayPlan[]
  shopping_list: Record<string, { name: string; times: number }[]>
  summary: PlanSummary
  citations: { title: string; category: string; score: number }[]
  agent_trace: TraceItem[]
  model_used: string
  risk_level: string
  retry_count: number
  thread_id: string
}

// ============================================================
// axios 实例
// ============================================================

const http = axios.create({
  baseURL: '/api',
  timeout: 180000,    // 3 分钟。大模型生成 7 天食谱确实可能跑很久，超时设短了会白等
})

// 请求拦截器：自动带 token。
// 每个请求手动加 header 太啰嗦而且容易漏
http.interceptors.request.use((config) => {
  const token = localStorage.getItem('nutri_token')
  if (token) config.headers.Authorization = `Bearer ${token}`
  return config
})

// 响应拦截器：把 {code,message,data} 的壳剥掉，直接返回 data。
// 这样业务代码里就少写一层 .data.data
http.interceptors.response.use(
  (res) => {
    const body = res.data
    if (body && typeof body.code === 'number' && body.code !== 200) {
      return Promise.reject(new Error(body.message || '请求失败'))
    }
    // 兼容两种返回：标准壳 {code,data} 和裸数据
    return body && 'data' in body ? body.data : body
  },
  (err) => {
    const msg = err.response?.data?.detail || err.response?.data?.message || err.message
    return Promise.reject(new Error(msg))
  }
)

// ============================================================
// 接口方法
// ============================================================

export const api = {
  // ---- 认证 ----
  register: (data: any) => http.post('/auth/register', data) as Promise<{ token: string; user: UserInfo }>,
  login: (data: { username: string; password: string }) =>
    http.post('/auth/login', data) as Promise<{ token: string; user: UserInfo }>,
  me: () => http.get('/auth/me') as Promise<UserInfo>,

  // ---- 用户 ----
  getUser: (id: number) => http.get(`/users/${id}`) as Promise<UserInfo>,
  updateUser: (id: number, data: any) => http.put(`/users/${id}`, data) as Promise<UserInfo>,

  // ---- 体检 ----
  createReport: (userId: number, data: any) => http.post(`/health/${userId}`, data),
  listReports: (userId: number) => http.get(`/health/${userId}/reports`) as Promise<any[]>,
  latestReport: (userId: number) => http.get(`/health/${userId}/latest`),
  getAnalysis: (userId: number) => http.get(`/health/${userId}/analysis`) as Promise<HealthAnalysis>,
  deleteReport: (reportId: number) => http.delete(`/health/report/${reportId}`),
  // 上传体检报告：文件走 multipart/form-data，由后端 OCR/解析后自动识别指标并分析。
  // 不要手动设置 Content-Type，浏览器会自动带上带 boundary 的 multipart 头
  uploadReport: (userId: number, file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    return http.post(`/health/${userId}/upload`, fd, { timeout: 180000 }) as Promise<any>
  },

  // ---- 偏好 ----
  getPreferences: (userId: number) => http.get(`/preferences/${userId}`) as Promise<any>,
  savePreferences: (userId: number, data: any) => http.post(`/preferences/${userId}`, data),

  // ---- 食谱 ----
  // 节点定义由后端返回，前端不硬编码节点名与中文标签
  getAgentNodes: () => http.get('/meal-plans/nodes') as Promise<{ nodes: Record<string, string>; total: number; engine?: string }>,
  // 多 Agent 角色定义：谁负责什么、会不会调模型、能把活交给谁
  getAgentRoles: () =>
    http.get('/meal-plans/agents') as Promise<{
      total: number
      entry: string
      static_edges: number
      agents: Array<{
        key: string
        label: string
        duty: string
        use_llm: boolean
        can_handoff: boolean
        handoff_to: string[]
        handoff_labels: string[]
      }>
    }>,
  listPlans: (userId: number) => http.get(`/meal-plans/${userId}`) as Promise<any[]>,
  getPlanDetail: (planId: number) => http.get(`/meal-plans/detail/${planId}`) as Promise<any>,
  deletePlan: (planId: number) => http.delete(`/meal-plans/${planId}`),
  generatePlan: (userId: number, planName: string) =>
    http.post(`/meal-plans/generate/${userId}?plan_name=${encodeURIComponent(planName)}`) as Promise<MealPlanResult>,
  // 提交营养师复核结论：approved=true 放行出报告，false 退回重做。
  // thread_id 就是那次被冻结的运行编号，后端靠它从断点续跑。
  reviewPlan: (threadId: string, body: { approved: boolean; note?: string; reviewer?: string }) =>
    http.post(`/meal-plans/review/${threadId}`, body) as Promise<any>,
  // 页面刷新后重新拉回待审批内容
  getPendingReview: (threadId: string) => http.get(`/meal-plans/review/${threadId}`) as Promise<any>,

  // ---- 对话 ----
  chat: (userId: number, message: string, sessionId = 'default') =>
    http.post(`/agent/chat/${userId}`, { message, session_id: sessionId }) as Promise<{
      answer: string
      citations: { title: string; category: string }[]
      session_id: string
    }>,
  analyze: (userId: number) => http.post(`/agent/analyze/${userId}`) as Promise<any>,
  getHistory: (userId: number, sessionId = 'default') =>
    http.get(`/agent/history/${userId}?session_id=${sessionId}`) as Promise<any[]>,
  clearHistory: (userId: number, sessionId = 'default') =>
    http.delete(`/agent/history/${userId}?session_id=${sessionId}`),

  // ---- 系统 ----
  systemInfo: () => http.get('/system/info') as Promise<any>,
  // 读取模型设置：后端只返回 has_key + 掩码 key_masked，永远没有明文 Key
  getSettings: () => http.get('/system/settings') as Promise<any>,
  // 保存模型设置：api_key 留空表示不修改原密钥；clear_key=true 才会清空
  updateSettings: (data: any) => http.put('/system/settings', data) as Promise<any>,
  // 用已保存的配置发一条最小请求验证连通性
  testLlm: () => http.post('/system/llm/test') as Promise<any>,
}

// ============================================================
// SSE 流式生成
// ============================================================

export interface StreamHandlers {
  onStart?: (data: { total: number; nodes: Record<string, string>; plan_name: string }) => void
  onNode?: (data: any) => void
  onDone?: (data: MealPlanResult) => void
  onError?: (message: string) => void
  // 高风险食谱会在 critic 的复核闸处挂起，后端推这个事件等你审批。
  // 它不是错误，所以单独一个回调，不能混进 onError。
  onInterrupt?: (data: { thread_id: string; review: any }) => void
}

/**
 * 用 fetch 手动消费 SSE 流。
 *
 * 为什么不用浏览器原生的 EventSource：
 * EventSource 只支持 GET 且不能加自定义 header（比如 Authorization），
 * 而且它的自动重连在"生成食谱"这种有副作用的请求上会导致重复生成。
 * fetch + ReadableStream 手写解析虽然麻烦十几行，但完全可控。
 *
 * 解析难点在"分包"：
 * 网络传输是按字节流来的，一条消息可能被切成两半
 * （比如 "data: {\"day" 和 ":1}" 分两次到）。
 * 所以必须维护一个 buffer，只处理完整的消息块，剩下的留到下次。
 */
export async function streamMealPlan(
  userId: number,
  planName: string,
  handlers: StreamHandlers,
): Promise<void> {
  const token = localStorage.getItem('nutri_token')
  const url = `/api/meal-plans/stream/${userId}?plan_name=${encodeURIComponent(planName)}`

  let resp: Response
  try {
    resp = await fetch(url, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    })
  } catch (e: any) {
    handlers.onError?.(`无法连接服务：${e.message}`)
    return
  }

  if (!resp.ok || !resp.body) {
    handlers.onError?.(`服务返回异常：HTTP ${resp.status}`)
    return
  }

  const reader = resp.body.getReader()
  const decoder = new TextDecoder('utf-8')
  let buffer = ''

  while (true) {
    const { done, value } = await reader.read()
    if (done) break

    // stream: true 让解码器知道"后面还有"，避免把一个多字节汉字切坏
    buffer += decoder.decode(value, { stream: true })

    // SSE 用空行分隔消息，所以按 \n\n 切
    const blocks = buffer.split('\n\n')
    buffer = blocks.pop() || ''   // 最后一段可能不完整，留到下一轮

    for (const block of blocks) {
      if (!block.trim()) continue

      let event = 'message'
      let dataStr = ''
      for (const line of block.split('\n')) {
        if (line.startsWith('event:')) event = line.slice(6).trim()
        else if (line.startsWith('data:')) dataStr += line.slice(5).trim()
      }
      if (!dataStr) continue

      try {
        const payload = JSON.parse(dataStr)
        if (event === 'start') handlers.onStart?.(payload)
        else if (event === 'node') handlers.onNode?.(payload)
        else if (event === 'done') handlers.onDone?.(payload)
        else if (event === 'interrupt') handlers.onInterrupt?.(payload)
        else if (event === 'error') handlers.onError?.(payload.message)
      } catch {
        // 单条消息解析失败不该让整个流断掉，跳过继续读
      }
    }
  }
}

export default api
