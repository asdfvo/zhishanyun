<template>
  <div class="plan-page">
    <!-- ============ 左：生成区 ============ -->
    <div class="main-col">
      <!-- 前置条件检查：缺数据时先拦住，别让用户点完等 20 秒才失败 -->
      <div v-if="missing.length" class="card card-pad warn-card">
        <div class="warn-head">
          <el-icon :size="18"><WarningFilled /></el-icon>
          <span>还差一点信息</span>
        </div>
        <ul class="warn-list">
          <li v-for="m in missing" :key="m.text">
            {{ m.text }}
            <a @click="$router.push(m.path)">去补全 →</a>
          </li>
        </ul>
      </div>

      <!-- 控制条 -->
      <div class="card card-pad control-card">
        <div class="control-left">
          <div class="plan-input">
            <label>方案名称</label>
            <el-input v-model="planName" placeholder="给这份食谱起个名字" :disabled="running" />
          </div>
          <div v-if="store.analysis" class="target-chip">
            <span>目标 {{ store.analysis.nutrition_targets?.calories || '—' }} kcal/天</span>
            <span class="dot" />
            <span>钠 &lt; {{ store.analysis.nutrition_targets?.sodium_mg || '—' }} mg</span>
          </div>
        </div>
        <el-button
          type="primary"
          size="large"
          :loading="running"
          :disabled="missing.length > 0"
          @click="handleGenerate"
        >
          <el-icon v-if="!running" style="margin-right:6px"><MagicStick /></el-icon>
          {{ running ? '生成中…' : '开始生成七天食谱' }}
        </el-button>
      </div>

      <!-- ============ 工作流进度 ============ -->
      <div class="card card-pad">
        <div class="card-title">
          <span>{{ done ? 'Agent 工作流' : running ? 'Agent 工作流' : '即将执行的流程' }}</span>
          <span class="sub">
            <template v-if="done">已完成 · {{ nodes.length }} 个节点</template>
            <template v-else-if="running">执行中 · {{ finishedCount }} / {{ nodes.length }}</template>
            <template v-else>共 {{ nodes.length }} 个节点 · 点上方按钮开始</template>
            <template v-if="retryTimes > 0"> · 已重试 {{ retryTimes }} 次</template>
          </span>
        </div>

        <!-- 总进度条只在真正开始后才出现，未开始时显示一条静态轨道会很怪 -->
        <div v-if="running || done" class="progress-track">
          <div class="progress-fill" :style="{ width: percent + '%' }" />
        </div>

        <div class="timeline">
          <div
            v-for="(n, i) in nodes"
            :key="n.key"
            class="tl-item"
            :class="'tl-' + n.status"
          >
            <div class="tl-marker">
              <el-icon v-if="n.status === 'done'" :size="13"><Check /></el-icon>
              <el-icon v-else-if="n.status === 'active'" :size="13" class="spin"><Loading /></el-icon>
              <span v-else class="tl-index">{{ i + 1 }}</span>
            </div>
            <div class="tl-body">
              <div class="tl-head">
                <span class="tl-label">{{ n.label }}</span>
                <span v-if="n.useLlm" class="tl-llm">调模型</span>
                <span v-if="n.ms != null" class="tl-ms num">{{ n.ms }}ms</span>
                <span v-if="n.status === 'active'" class="tl-tag">进行中</span>
              </div>
              <div v-if="n.duty" class="tl-duty">{{ n.duty }}</div>
              <div v-if="n.info" class="tl-info">{{ n.info }}</div>

              <!-- 多 Agent 版专有：这个角色把活交给了谁、依据是什么。
                   这是"多 Agent 协作"在界面上唯一看得见的证据，
                   所以单独一行，不和 ms/进度混在一起 -->
              <div v-if="n.handoff" class="tl-handoff">
                <span class="th-arrow">→</span>
                <span class="th-to">交给 {{ n.handoff.to_label }}</span>
                <span v-if="n.handoff.reason" class="th-reason">{{ n.handoff.reason }}</span>
              </div>

              <!-- 每个节点的产出摘要：让"进度"不只是转圈，而是有内容的推进 -->
              <div v-if="n.detail" class="tl-detail">
                <template v-if="n.kind === 'analysis'">
                  <el-tag
                    v-for="a in n.detail.abnormal?.slice(0, 5)"
                    :key="a.label"
                    :type="a.level === 'danger' ? 'danger' : 'warning'"
                    size="small"
                    effect="plain"
                  >
                    {{ a.label }}
                  </el-tag>
                  <span v-if="(n.detail.abnormal?.length || 0) > 5" class="more">
                    等 {{ n.detail.abnormal.length }} 项
                  </span>
                </template>

                <template v-else-if="n.kind === 'retrieval'">
                  <el-tag
                    v-for="c in n.detail.citations?.slice(0, 4)"
                    :key="c.title"
                    size="small"
                    effect="plain"
                    type="info"
                  >
                    {{ c.title }}
                  </el-tag>
                </template>

                <template v-else-if="n.kind === 'validate'">
                  <span v-if="n.detail.passed" class="v-pass">
                    <el-icon :size="13"><CircleCheck /></el-icon> 全部指标达标
                  </span>
                  <span v-else class="v-fail">
                    <el-icon :size="13"><CircleClose /></el-icon>
                    {{ n.detail.issues?.[0] || '存在问题' }}
                  </span>
                </template>
              </div>
            </div>
          </div>
        </div>
      </div>

      <!-- ============ 生成结果 ============ -->
      <div v-if="done && result" class="card card-pad result-card">
        <div class="card-title">
          <span>生成完成</span>
          <el-button text type="primary" @click="$router.push(`/meal-plan/${result.plan_id}`)">
            查看完整详情 →
          </el-button>
        </div>

        <!-- 如果真的没过校验，明说，不要粉饰 -->
        <div v-if="!result.summary?.passed" class="not-passed">
          <el-icon :size="15"><WarningFilled /></el-icon>
          <div>
            <b>这份食谱有指标未完全达标</b>
            <ul>
              <li v-for="(iss, i) in result.summary?.issues?.slice(0, 3)" :key="i">{{ iss }}</li>
            </ul>
          </div>
        </div>

        <div v-if="result.summary?.medical_alert" class="medical-alert">
          {{ result.summary.medical_alert }}
        </div>

        <!-- 统计条 -->
        <div class="stat-row">
          <div class="stat-cell">
            <div class="s-label">平均热量</div>
            <div class="s-val num">{{ result.summary?.avg_calories }}<span>kcal</span></div>
            <div class="s-sub">目标 {{ result.summary?.target_calories }}</div>
          </div>
          <div class="stat-cell">
            <div class="s-label">平均蛋白质</div>
            <div class="s-val num">{{ result.summary?.avg_protein }}<span>g</span></div>
            <div class="s-sub">目标 {{ result.summary?.target_protein }}g</div>
          </div>
          <div class="stat-cell">
            <div class="s-label">平均钠摄入</div>
            <div class="s-val num">{{ result.summary?.avg_sodium }}<span>mg</span></div>
            <div class="s-sub">上限 {{ result.summary?.target_sodium }}</div>
          </div>
          <div class="stat-cell">
            <div class="s-label">模型</div>
            <div class="s-val-text">{{ modelShort }}</div>
            <div class="s-sub">{{ result.summary?.retry_count }} 次生成</div>
          </div>
        </div>

        <!-- 七天预览 -->
        <div class="week-preview">
          <div v-for="d in result.days" :key="d.day" class="day-cell">
            <div class="dc-head">
              <span class="dc-day">{{ d.weekday }}</span>
              <span class="dc-cal num">{{ Math.round(d.total_calories) }}</span>
            </div>
            <div class="dc-meals">
              <div v-for="(m, mi) in d.meals" :key="mi" class="dc-meal">
                <span class="dc-type">{{ m.meal_type }}</span>
                <span class="dc-name">{{ m.dishes?.slice(0, 2).join(' / ') }}</span>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- ============ 右：历史 ============ -->
    <div class="side-col">
      <div class="card card-pad">
        <div class="card-title">
          <span>历史食谱</span>
          <span class="sub">{{ history.length }} 份</span>
        </div>
        <div v-if="history.length === 0" class="empty-hint">还没有生成过食谱</div>
        <div v-else class="history-list">
          <div
            v-for="h in history"
            :key="h.id"
            class="history-item"
            @click="$router.push(`/meal-plan/${h.id}`)"
          >
            <div class="h-main">
              <div class="h-name">{{ h.plan_name }}</div>
              <div class="h-time">
                {{ formatTime(h.created_at) }}
                <span v-if="h.retry_count > 1"> · 重试 {{ h.retry_count - 1 }} 次</span>
              </div>
            </div>
            <span class="risk-badge" :class="'risk-' + (h.risk_level || 'low')">
              {{ riskText(h.risk_level) }}
            </span>
          </div>
        </div>
      </div>

      <div class="card card-pad how-card">
        <div class="card-title"><span>本次会遵守的约束</span></div>
        <div class="constraint-list">
          <div class="ct-item">
            <span class="ct-label danger">医学禁忌</span>
            <span class="ct-val">
              {{ store.analysis?.forbidden_foods?.length
                ? store.analysis.forbidden_foods.slice(0, 6).join('、') + ' 等 ' + store.analysis.forbidden_foods.length + ' 项'
                : '无（未发现需要忌口的指标）' }}
            </span>
          </div>
          <div class="ct-item">
            <span class="ct-label danger">过敏原</span>
            <span class="ct-val">
              {{ allergies.length ? allergies.join('、') : '未设置' }}
            </span>
          </div>
          <div class="ct-item">
            <span class="ct-label">热量目标</span>
            <span class="ct-val num">{{ store.analysis?.nutrition_targets?.calories || '—' }} kcal/天</span>
          </div>
          <div class="ct-item">
            <span class="ct-label">钠上限</span>
            <span class="ct-val num">{{ store.analysis?.nutrition_targets?.sodium_mg || '—' }} mg/天</span>
          </div>
          <div class="ct-item">
            <span class="ct-label">每日餐数</span>
            <span class="ct-val">{{ prefs?.meal_count || 3 }} 餐</span>
          </div>
        </div>
        <p class="how-note">
          校验节点会逐条核对以上约束。任何一条不满足（尤其是过敏原），
          整份食谱都会被退回重做，最多重试
          {{ store.systemInfo?.agent?.max_retries ?? 2 }} 次。
        </p>
      </div>
    </div>

    <!-- ============ 人工复核弹窗 ============
         interrupt 不是报错，是"图冻结了，等人"。所以这里既不给红色错误提示，
         也不提供"重试"按钮，只给两个业务动作：放行 或 驳回重做。 -->
    <el-dialog
      v-model="reviewVisible"
      title="高风险食谱待营养师复核"
      width="760px"
      :close-on-click-modal="false"
      :show-close="false"
    >
      <div v-if="review" class="review-body">
        <div class="review-meta">
          <span class="rm-item">用户：{{ review.username || '—' }}</span>
          <span class="rm-item">风险等级：{{ review.risk_level || '—' }}</span>
          <span class="rm-item">已重做：{{ review.round || 0 }} 次</span>
        </div>

        <div class="review-conds">
          <span v-for="c in review.conditions || []" :key="c" class="cond-chip">{{ c }}</span>
        </div>

        <div class="review-block">
          <div class="rb-title">七天菜单摘要</div>
          <div class="menu-row" v-for="m in review.menu || []" :key="m.day">
            <span class="mr-day">第 {{ m.day }} 天</span>
            <span class="mr-cal">{{ Math.round(m.calories || 0) }} kcal</span>
            <span class="mr-dishes">{{ (m.dishes || []).join('、') }}</span>
          </div>
        </div>

        <div class="review-block" v-if="(review.issues || []).length">
          <div class="rb-title">校验发现的问题</div>
          <ul class="issue-list">
            <li v-for="(it, i) in review.issues" :key="i">{{ it }}</li>
          </ul>
        </div>

        <div class="review-block">
          <div class="rb-title">复核意见（驳回时必填，会作为重做的修正指令）</div>
          <el-input
            v-model="reviewNote"
            type="textarea"
            :rows="3"
            placeholder="例如：第 3 天钠偏高，把腌制品换成清蒸做法"
          />
        </div>

        <p class="review-hint">
          这张图现在处于冻结状态，State 存在 checkpointer 里。
          你点任何一个按钮，流程都会从断点继续，不会重跑已经完成的体检分析和七天食谱生成。
        </p>
      </div>

      <template #footer>
        <el-button :loading="reviewLoading" @click="submitReview(false)">驳回并重做</el-button>
        <el-button type="primary" :loading="reviewLoading" @click="submitReview(true)">
          通过并出报告
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import {
  MagicStick, Check, Loading, WarningFilled, CircleCheck, CircleClose,
} from '@element-plus/icons-vue'
import api, { streamMealPlan, type MealPlanResult } from '@/api'
import { useUserStore } from '@/stores/user'

const store = useUserStore()

const planName = ref('智能周食谱')
const running = ref(false)
const done = ref(false)
const result = ref<MealPlanResult | null>(null)
const history = ref<any[]>([])
const percent = ref(0)
const retryTimes = ref(0)
// 偏好后端没设置时返回的是默认值对象，所以初值给 null 也能安全渲染
const prefs = ref<any>(null)

// ---- 人工复核（高风险时的 interrupt 挂起）----
// reviewThreadId 是后端交回来的"工单号"，也是 LangGraph 的 thread_id。
// 没有它就没法 resume，所以它必须完整带回后端，不能只在前端当展示用。
const reviewVisible = ref(false)
const reviewLoading = ref(false)
const reviewNote = ref('')
const reviewThreadId = ref('')
const review = ref<any>(null)

// 过敏原单独抽出来：模板里要判断"有没有"而不是"是不是空数组"
const allergies = computed<string[]>(() => {
  const a = prefs.value?.allergies
  if (!a) return []
  return Array.isArray(a) ? a.filter(Boolean) : []
})

interface NodeState {
  key: string
  label: string
  kind: string
  duty?: string
  useLlm?: boolean
  status: 'pending' | 'active' | 'done'
  ms?: number
  info?: string
  detail?: any
  handoff?: { to_label?: string; reason?: string } | null
}

const nodes = reactive<NodeState[]>([])

// 七个角色的职责定义（来自 /agents）。拉不到就退化成只有名字，
// 不影响主流程 —— 职责只是展示，不是运行依赖。
const roles = ref<Array<{ key: string; label: string; duty: string; use_llm: boolean }>>([])

const finishedCount = computed(() => nodes.filter(n => n.status === 'done').length)

const modelShort = computed(() => {
  const m = result.value?.model_used || ''
  if (!m) return '—'
  if (m.includes('rule-engine')) return '规则引擎'
  return m
})

// 前置条件：没体检就没法算营养目标，没偏好也能生成但效果差
const missing = computed(() => {
  const out: { text: string; path: string }[] = []
  if (!store.analysis || !store.analysis.risk_flags?.length) {
    out.push({ text: '还没有体检数据，无法计算营养目标', path: '/health' })
  }
  return out
})

function riskText(lv: string) {
  return { high: '高风险', medium: '中风险', low: '低风险' }[lv] || '—'
}

function formatTime(t: string) {
  return t ? t.replace('T', ' ').slice(0, 16) : ''
}

// 节点 key → 语义类别。
// 模板只关心「这一步产出的是分析结论 / 检索依据 / 配餐 / 校验 / 汇总」，
// 用语义类别而不是角色英文名驱动渲染。
const KEY_KIND: Record<string, string> = {
  intake: 'intake',
  analyst: 'analysis',
  researcher: 'retrieval',
  safety_officer: 'safety',
  planner: 'plan',
  critic: 'validate',
  packager: 'final',
}

function resetNodes(nodeMap?: Record<string, string>) {
  nodes.length = 0
  const map = nodeMap || {
    intake: '档案管理员',
    analyst: '体检分析师',
    researcher: '知识检索员',
    safety_officer: '安全审查员',
    planner: '食谱规划师',
    critic: '营养质检员',
    packager: '采购汇总员',
  }
  for (const [key, label] of Object.entries(map)) {
    nodes.push({ key, label, kind: KEY_KIND[key] || key, status: 'pending' })
  }
  applyRoles()
}

/** 把角色职责、是否调用模型补到节点上（来自 /agents 接口） */
function applyRoles() {
  if (!roles.value.length) return
  for (const n of nodes) {
    const r = roles.value.find(x => x.key === n.key)
    if (r) {
      n.duty = r.duty
      n.useLlm = r.use_llm
    }
  }
}

// 首次进页面就把"即将执行的流程"渲染出来，否则这块是空白卡片，用户不知道点按钮后会发生什么
async function loadNodeDefs() {
  // 先拉角色职责（拿不到也不影响，只是少了分工说明）
  try {
    const r = await api.getAgentRoles()
    roles.value = r?.agents || []
  } catch {
    roles.value = []
  }

  try {
    const r = await api.getAgentNodes()
    if (nodes.length === 0 && r?.nodes) resetNodes(r.nodes)
  } catch {
    resetNodes()
  }
}

async function handleGenerate() {
  if (running.value) return

  running.value = true
  done.value = false
  result.value = null
  percent.value = 0
  retryTimes.value = 0
  resetNodes()

  await streamMealPlan(store.userId, planName.value, {
    onStart: (data) => {
      resetNodes(data.nodes)
    },

    onNode: (data) => {
      const idx = nodes.findIndex(n => n.key === data.node)
      if (idx >= 0) {
        nodes[idx].status = 'done'
        nodes[idx].ms = data.ms
        nodes[idx].info = data.info
        nodes[idx].detail = data
        // 带回 handoff：这个角色把活交给了谁、为什么。
        nodes[idx].handoff = data.handoff || null
      }
      // 重试会让规划师再次执行，措辞是"第 N 版"
      if (data.node === 'planner' && data.info) {
        const m = data.info.match(/第\s*(\d+)\s*[次版]/)
        if (m) retryTimes.value = Math.max(0, parseInt(m[1]) - 1)
      }

      // 把下一个未完成节点标成"进行中"，让用户知道现在卡在哪一步
      const next = nodes.find(n => n.status === 'pending')
      if (next) next.status = 'active'

      percent.value = data.percent || Math.round(((idx + 1) / nodes.length) * 100)
    },

    onDone: async (data) => {
      result.value = data
      done.value = true
      running.value = false
      percent.value = 100
      nodes.forEach(n => { if (n.status !== 'done') n.status = 'done' })
      // 重试次数以后端最终状态为准，比前端自己数更可靠
      retryTimes.value = Math.max(0, (data.retry_count || 1) - 1)
      ElMessage.success('食谱生成完成')
      await loadHistory()
      await store.fetchAnalysis()
    },

    onError: (msg) => {
      running.value = false
      ElMessage.error(msg || '生成失败')
      nodes.forEach(n => { if (n.status === 'active') n.status = 'pending' })
    },

    // 高风险用户走到 human_review 会挂起。这里不是"失败"，是"轮到你决策"，
    // 所以弹窗、不报错，也不允许直接关掉——必须给出放行或驳回的结论。
    onInterrupt: (data) => {
      reviewThreadId.value = data.thread_id
      review.value = data.review
      reviewNote.value = ''
      reviewVisible.value = true
      running.value = false

      const hr = nodes.find(n => n.key === 'human_review')
      if (hr) hr.status = 'active'

      ElMessage.warning('该用户属于高风险，食谱已冻结，等待你复核')
    },
  })
}

/**
 * 提交复核结论。
 *
 * 两个分支都要处理：
 *   后端返回 pending_review → 说明驳回了，并且重做后仍是高风险，会再挂起一次
 *   返回正常结果           → 说明放行了，这份食谱可以落库交付
 */
async function submitReview(approved: boolean) {
  if (!reviewThreadId.value || reviewLoading.value) return

  if (!approved && !reviewNote.value.trim()) {
    ElMessage.warning('驳回请写明原因，否则重做时模型不知道改什么')
    return
  }

  reviewLoading.value = true
  try {
    const r: any = await api.reviewPlan(reviewThreadId.value, {
      approved,
      note: reviewNote.value.trim(),
      reviewer: '营养师',
    })

    if (r?.status === 'pending_review') {
      review.value = r.review
      reviewNote.value = ''
      ElMessage.warning('已驳回并重做，这是新一版，请再次复核')
      return
    }

    reviewVisible.value = false
    result.value = r
    done.value = true
    percent.value = 100
    nodes.forEach(n => { if (n.status !== 'done') n.status = 'done' })
    retryTimes.value = Math.max(0, (r?.retry_count || 1) - 1)
    ElMessage.success('复核完成，食谱已交付')
    await loadHistory()
    await store.fetchAnalysis()
  } catch (e: any) {
    ElMessage.error(e?.message || '复核失败')
  } finally {
    reviewLoading.value = false
  }
}

async function loadHistory() {
  try {
    history.value = await api.listPlans(store.userId)
  } catch {
    history.value = []
  }
}

async function loadPrefs() {
  try {
    prefs.value = await api.getPreferences(store.userId)
  } catch {
    prefs.value = null
  }
}

onMounted(async () => {
  if (!store.analysis) await store.fetchAnalysis()
  await Promise.all([loadHistory(), loadPrefs(), loadNodeDefs()])
})
</script>

<style scoped>
.plan-page {
  display: grid;
  grid-template-columns: 1.7fr 1fr;
  gap: 16px;
  align-items: start;
}

.main-col {
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-width: 0;
}

/* ---------------- 前置提示 ---------------- */
.warn-card {
  background: var(--warn-bg);
  border-color: #f5e3c2;
}
.warn-head {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: 13.5px;
  font-weight: 600;
  color: #8a6416;
  margin-bottom: 9px;
}
.warn-list {
  margin: 0;
  padding-left: 18px;
  font-size: 12.5px;
  color: #8a6416;
  line-height: 1.9;
}
.warn-list a {
  color: var(--brand-dark);
  font-weight: 600;
  cursor: pointer;
  margin-left: 4px;
}
.warn-list a:hover { text-decoration: underline; }

/* ---------------- 控制条 ---------------- */
.control-card {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 20px;
  flex-wrap: wrap;
}
.control-left { flex: 1; min-width: 240px; }
.plan-input label {
  display: block;
  font-size: 12px;
  color: var(--text-3);
  margin-bottom: 6px;
}
.target-chip {
  display: flex;
  align-items: center;
  gap: 9px;
  margin-top: 10px;
  font-size: 11.5px;
  color: var(--text-3);
}
.target-chip .dot {
  width: 3px;
  height: 3px;
  border-radius: 50%;
  background: #ccd6d1;
}

/* ---------------- 进度 ---------------- */
.progress-track {
  height: 4px;
  background: #eef2f0;
  border-radius: 3px;
  overflow: hidden;
  margin-bottom: 20px;
}
.progress-fill {
  height: 100%;
  border-radius: 3px;
  background: linear-gradient(90deg, #3fb37f, #237a54);
  transition: width .45s cubic-bezier(.22,.61,.36,1);
}

.timeline {
  display: flex;
  flex-direction: column;
}

.tl-item {
  display: flex;
  gap: 13px;
  padding-bottom: 18px;
  position: relative;
}
.tl-item:last-child { padding-bottom: 0; }

/* 竖线：用伪元素画，连到下一个节点 */
.tl-item::before {
  content: '';
  position: absolute;
  left: 12px;
  top: 26px;
  bottom: 0;
  width: 1.5px;
  background: var(--line);
}
.tl-item:last-child::before { display: none; }
.tl-done::before { background: var(--brand-border); }

.tl-marker {
  width: 25px;
  height: 25px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  flex-shrink: 0;
  font-size: 11px;
  font-weight: 600;
  background: #f2f5f4;
  color: var(--text-3);
  border: 1.5px solid transparent;
  z-index: 1;
  transition: all .25s;
}
.tl-done .tl-marker {
  background: var(--brand);
  color: #fff;
}
.tl-active .tl-marker {
  background: #fff;
  border-color: var(--brand);
  color: var(--brand);
}
.tl-index { font-size: 11px; }
.spin { animation: spin 1s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }

.tl-body { flex: 1; padding-top: 2px; min-width: 0; }
.tl-head {
  display: flex;
  align-items: center;
  gap: 9px;
  margin-bottom: 2px;
}
.tl-label {
  font-size: 13px;
  font-weight: 600;
  color: var(--text-2);
}
.tl-done .tl-label { color: var(--text-1); }
.tl-active .tl-label { color: var(--brand-dark); }

.tl-ms {
  font-size: 10.5px;
  color: var(--text-3);
  background: #f4f7f6;
  padding: 0 5px;
  border-radius: 3px;
}
.tl-tag {
  font-size: 10px;
  color: var(--brand);
  background: var(--brand-light);
  padding: 1px 7px;
  border-radius: 9px;
  font-weight: 600;
  animation: soft-pulse 1.4s ease-in-out infinite;
}

.tl-info {
  font-size: 11.5px;
  color: var(--text-3);
  line-height: 1.6;
}

/* 职责说明：常驻显示，未运行时也能看出这个角色管什么 */
.tl-duty {
  font-size: 11.5px;
  color: var(--text-3);
  line-height: 1.6;
}
/* "调模型"标记：区分哪些角色真的会调大模型，其余是确定性规则 */
.tl-llm {
  font-size: 10px;
  padding: 0 4px;
  border-radius: 3px;
  color: var(--brand);
  background: rgba(47, 158, 110, 0.1);
  white-space: nowrap;
}

/* 移交记录：一行小字，箭头用主题色，理由压暗 */
.tl-handoff {
  display: flex;
  align-items: baseline;
  gap: 5px;
  flex-wrap: wrap;
  margin-top: 4px;
  font-size: 11.5px;
  line-height: 1.6;
}
.th-arrow {
  color: var(--brand);
  font-weight: 700;
}
.th-to {
  color: var(--brand);
  font-weight: 600;
  white-space: nowrap;
}
.th-reason {
  color: var(--text-3);
}

.tl-detail {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 8px;
  align-items: center;
}
.more { font-size: 11px; color: var(--text-3); }
.v-pass {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  color: var(--brand-dark);
  font-weight: 600;
}
.v-fail {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  color: var(--danger);
}

/* ---------------- 结果 ---------------- */
.not-passed {
  display: flex;
  gap: 9px;
  padding: 12px 14px;
  border-radius: var(--radius-sm);
  background: var(--warn-bg);
  border: 1px solid #f5e3c2;
  margin-bottom: 14px;
  color: #8a6416;
}
.not-passed b { font-size: 12.5px; display: block; margin-bottom: 3px; }
.not-passed ul {
  margin: 0;
  padding-left: 16px;
  font-size: 11.5px;
  line-height: 1.7;
}

.medical-alert {
  padding: 12px 14px;
  border-radius: var(--radius-sm);
  background: var(--danger-bg);
  border: 1px solid #f6d5d5;
  color: #8f3232;
  font-size: 12px;
  line-height: 1.7;
  margin-bottom: 14px;
}

.stat-row {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 1px;
  background: var(--line);
  border-radius: var(--radius-sm);
  overflow: hidden;
  margin-bottom: 16px;
}
.stat-cell {
  background: #fbfdfc;
  padding: 13px 14px;
}
.s-label { font-size: 11px; color: var(--text-3); margin-bottom: 4px; }
.s-val {
  font-size: 19px;
  font-weight: 700;
  letter-spacing: -.5px;
}
.s-val span {
  font-size: 10.5px;
  font-weight: 400;
  color: var(--text-3);
  margin-left: 2px;
}
.s-val-text {
  font-size: 13px;
  font-weight: 600;
  margin: 4px 0 1px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.s-sub { font-size: 10.5px; color: var(--text-3); margin-top: 2px; }

/* 七天预览 */
.week-preview {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
  gap: 10px;
}
.day-cell {
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  padding: 10px 11px;
  background: #fcfdfd;
  transition: border-color .15s, background .15s;
}
.day-cell:hover {
  border-color: var(--brand-border);
  background: #f9fdfb;
}
.dc-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  margin-bottom: 7px;
  padding-bottom: 7px;
  border-bottom: 1px dashed var(--line);
}
.dc-day { font-size: 12px; font-weight: 700; color: var(--brand-dark); }
.dc-cal { font-size: 10.5px; color: var(--text-3); }
.dc-meals { display: flex; flex-direction: column; gap: 4px; }
.dc-meal {
  display: flex;
  gap: 5px;
  font-size: 11px;
  line-height: 1.5;
}
.dc-type {
  color: var(--text-3);
  flex-shrink: 0;
  font-size: 10px;
  padding-top: 1px;
}
.dc-name {
  color: var(--text-2);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* ---------------- 右侧 ---------------- */
.side-col {
  display: flex;
  flex-direction: column;
  gap: 16px;
  position: sticky;
  top: 0;
}

.empty-hint {
  font-size: 12.5px;
  color: var(--text-3);
  text-align: center;
  padding: 20px 0;
}

.history-list { display: flex; flex-direction: column; }
.history-item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 11px 8px;
  border-radius: var(--radius-sm);
  cursor: pointer;
  border-bottom: 1px solid #f4f6f5;
  transition: background .15s;
}
.history-item:last-child { border-bottom: none; }
.history-item:hover { background: #f8fbfa; }
.h-main { flex: 1; min-width: 0; }
.h-name {
  font-size: 12.5px;
  font-weight: 600;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.h-time { font-size: 11px; color: var(--text-3); margin-top: 1px; }

.how-card { background: #fbfdfc; }

/* 约束清单：左标签右取值，标签定宽对齐，扫读时眼睛不用来回找 */
.constraint-list {
  display: flex;
  flex-direction: column;
  gap: 1px;
  background: var(--line);
  border-radius: var(--radius-sm);
  overflow: hidden;
}
.ct-item {
  display: flex;
  gap: 10px;
  padding: 9px 11px;
  background: #fbfdfc;
  font-size: 11.5px;
  line-height: 1.6;
}
.ct-label {
  flex-shrink: 0;
  width: 58px;
  color: var(--text-3);
  font-weight: 600;
}
.ct-label.danger { color: #b0632a; }
.ct-val {
  flex: 1;
  min-width: 0;
  color: var(--text-2);
  word-break: break-all;
}

.how-note {
  margin: 12px 0 0;
  padding-top: 11px;
  border-top: 1px dashed var(--line);
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--text-3);
}

/* ---- 人工复核弹窗 ---- */
.review-meta {
  display: flex;
  gap: 18px;
  font-size: 12.5px;
  color: var(--text-2);
  margin-bottom: 10px;
}

.review-conds {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 14px;
}

.cond-chip {
  font-size: 11.5px;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--danger-soft, #fdeaea);
  color: var(--danger, #c0392b);
}

.review-block {
  margin-bottom: 14px;
}

.rb-title {
  font-size: 12px;
  font-weight: 500;
  color: var(--text-2);
  margin-bottom: 6px;
}

.menu-row {
  display: grid;
  grid-template-columns: 64px 72px 1fr;
  gap: 10px;
  padding: 5px 0;
  border-bottom: 1px dashed var(--line);
  font-size: 12px;
  line-height: 1.6;
}

.mr-day { color: var(--text-2); }
.mr-cal { color: var(--text-3); font-variant-numeric: tabular-nums; }
.mr-dishes { color: var(--text-1); }

.issue-list {
  margin: 0;
  padding-left: 18px;
  font-size: 12px;
  line-height: 1.8;
  color: var(--danger, #c0392b);
}

.review-hint {
  margin: 6px 0 0;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--text-3);
}

@media (max-width: 1280px) {
  .plan-page { grid-template-columns: 1fr; }
  .side-col { position: static; }
  .stat-row { grid-template-columns: repeat(2, 1fr); }
}
</style>
