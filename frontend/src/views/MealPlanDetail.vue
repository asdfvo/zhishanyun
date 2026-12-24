<template>
  <div v-if="loading" class="loading-wrap">
    <el-icon :size="22" class="spin"><Loading /></el-icon>
    <span>加载中…</span>
  </div>

  <div v-else-if="!plan" class="card card-pad">
    <el-empty description="食谱不存在或已删除">
      <el-button type="primary" @click="$router.push('/meal-plan')">返回生成页</el-button>
    </el-empty>
  </div>

  <div v-else class="detail-page">
    <!-- ============ 头部信息 ============ -->
    <div class="card card-pad head-card fade-up">
      <div class="head-left">
        <h2 class="head-title">{{ plan.plan_name }}</h2>
        <div class="head-meta">
          <span>{{ formatTime(plan.created_at) }}</span>
          <span class="sep">·</span>
          <span>生成 {{ plan.retry_count }} 次</span>
          <span class="sep">·</span>
          <span>{{ modelShort }}</span>
          <span class="sep">·</span>
          <span class="risk-badge" :class="'risk-' + (plan.risk_level || 'low')">
            {{ riskText(plan.risk_level) }}
          </span>
        </div>
      </div>
      <div class="head-right">
        <el-button @click="handleDelete" :loading="deleting">
          <el-icon style="margin-right:4px"><Delete /></el-icon>删除
        </el-button>
        <el-button type="primary" @click="$router.push('/meal-plan')">
          <el-icon style="margin-right:4px"><Refresh /></el-icon>重新生成
        </el-button>
      </div>
    </div>

    <!-- 未达标 / 就医提示 -->
    <div v-if="summary && !summary.passed" class="card card-pad flag-card warn">
      <div class="fc-head"><el-icon><WarningFilled /></el-icon> 部分指标未达标</div>
      <ul v-if="otherIssues.length" class="fc-list">
        <li v-for="(i, k) in otherIssues" :key="k">{{ i }}</li>
      </ul>
      <!-- 安全类问题在下面的「安全审查」里带证据逐条展示，
           这里只留一句指引，避免同一句话在一屏里出现两遍 -->
      <p v-if="safetyIssueCount" class="fc-text fc-more">
        另有 {{ safetyIssueCount }} 项安全类问题（过敏原 / 无法确认成分），
        已在「指标与依据 · 安全审查」中逐条列出
      </p>
    </div>
    <div v-if="summary?.medical_alert" class="card card-pad flag-card danger">
      <div class="fc-head"><el-icon><FirstAidKit /></el-icon> 就医提醒</div>
      <p class="fc-text">{{ summary.medical_alert }}</p>
    </div>

    <!-- ============ Tabs ============ -->
    <div class="card card-pad tabs-card fade-up">
      <el-tabs v-model="tab">
        <!-- ---------- 七天食谱 ---------- -->
        <el-tab-pane label="七天食谱" name="week">
          <div class="day-tabs">
            <div
              v-for="d in days"
              :key="d.day"
              class="day-tab"
              :class="{ on: activeDay === d.day }"
              @click="activeDay = d.day"
            >
              <span class="dt-week">{{ d.weekday }}</span>
              <span class="dt-cal num">{{ Math.round(d.total_calories) }}</span>
            </div>
          </div>

          <div v-if="currentDay" class="day-body">
            <div class="day-summary">
              <div class="ds-item">
                <span class="ds-label">当日热量</span>
                <span class="ds-val num">{{ Math.round(currentDay.total_calories) }}<i>kcal</i></span>
              </div>
              <div class="ds-item">
                <span class="ds-label">蛋白质</span>
                <span class="ds-val num">{{ dayNutrient('protein_g') }}<i>g</i></span>
              </div>
              <div class="ds-item">
                <span class="ds-label">脂肪</span>
                <span class="ds-val num">{{ dayNutrient('fat_g') }}<i>g</i></span>
              </div>
              <div class="ds-item">
                <span class="ds-label">碳水</span>
                <span class="ds-val num">{{ dayNutrient('carbs_g') }}<i>g</i></span>
              </div>
              <div class="ds-item" :class="{ over: isSodiumOver }">
                <span class="ds-label">钠</span>
                <span class="ds-val num">{{ dayNutrient('sodium_mg') }}<i>mg</i></span>
              </div>
            </div>

            <div class="meal-list">
              <div v-for="(m, i) in currentDay.meals" :key="i" class="meal-card">
                <div class="meal-head">
                  <span class="meal-type">{{ m.meal_type }}</span>
                  <span class="meal-cal num">{{ Math.round(m.calories) }} kcal</span>
                </div>

                <div class="meal-dishes">
                  <span v-for="(dish, di) in m.dishes" :key="di" class="dish">{{ dish }}</span>
                </div>

                <div class="meal-macros">
                  <span>蛋白 {{ m.protein_g }}g</span>
                  <span>脂肪 {{ m.fat_g }}g</span>
                  <span>碳水 {{ m.carbs_g }}g</span>
                  <span>钠 {{ Math.round(m.sodium_mg) }}mg</span>
                  <span v-if="m.cooking_minutes">约 {{ m.cooking_minutes }} 分钟</span>
                </div>

                <div v-if="m.tips" class="meal-tip">
                  <el-icon :size="12"><Opportunity /></el-icon>{{ m.tips }}
                </div>
              </div>
            </div>

            <div v-if="currentDay.note" class="day-note">
              <el-icon :size="13"><InfoFilled /></el-icon>{{ currentDay.note }}
            </div>
          </div>
        </el-tab-pane>

        <!-- ---------- 购物清单 ---------- -->
        <el-tab-pane :label="`购物清单 (${shoppingCount})`" name="shopping">
          <p class="tab-hint">按七天食谱里的出现次数汇总，"×3" 表示这周要吃三次。</p>
          <div class="shopping-grid">
            <div v-for="(items, cat) in plan.shopping_list" :key="cat" class="shop-group">
              <div class="sg-head">{{ cat }}</div>
              <div class="sg-items">
                <div v-for="it in items" :key="it.name" class="shop-item">
                  <span class="si-name">{{ it.name }}</span>
                  <span class="si-times num">×{{ it.times }}</span>
                </div>
              </div>
            </div>
          </div>
        </el-tab-pane>

        <!-- ---------- 指标依据 ---------- -->
        <el-tab-pane label="指标与依据" name="basis">
          <p class="tab-hint">生成这份食谱时用到的判定结果和知识库依据。</p>

          <!-- ---------- 安全审查：两层分开显示 ----------
               规则层是确定性的（数值加总、成分表反查），语义层是模型补充的。
               分开显示的价值在于：能看出这一版到底是"规则确认安全"，
               还是"规则没查出来、模型也没发现问题"——后者更弱，要标出来。 -->
          <div class="safety-card">
            <div class="sc-head">
              <span class="sc-title">安全审查</span>
              <span class="sc-badge" :class="passed ? 'sc-ok' : 'sc-bad'">
                {{ passed ? '通过' : '有未达标项' }}
              </span>
            </div>

            <div class="sc-row">
              <span class="sc-step">第一道</span>
              <span class="sc-name">规则审查</span>
              <span class="sc-tag">确定性</span>
              <span class="sc-result" :class="allergenHits.length ? 'sc-fail' : 'sc-pass'">
                {{ allergenHits.length ? `命中 ${allergenHits.length} 项过敏原` : '未发现过敏原与禁忌' }}
              </span>
            </div>
            <div v-if="allergenHits.length" class="sc-detail">
              <div v-for="(h, i) in allergenHits" :key="i" class="sc-hit">
                <span class="sc-hit-day">第 {{ (h.days || []).join('、') }} 天</span>
                <!-- 餐次名如果已经包含菜名（数据里 meal.name 常是「小米粥 + 水煮蛋」这种拼接），
                     就不再重复显示，否则一行里「水煮蛋」会出现两次 -->
                <span
                  v-if="!String(h.meal || '').includes(String(h.dish || ''))"
                  class="sc-hit-meal"
                >{{ h.meal }}</span>
                <span class="sc-hit-body">
                  含 <b>{{ h.allergen }}</b>
                  <template v-if="h.dish">· 「{{ h.dish }}」</template>
                  <span class="sc-hit-ch">{{ h.channel }}</span>
                </span>
              </div>
            </div>

            <div class="sc-row">
              <span class="sc-step">第二道</span>
              <span class="sc-name">语义复核</span>
              <span class="sc-tag">大模型</span>
              <span class="sc-result" :class="semantic.ran ? 'sc-pass' : 'sc-skip'">
                <template v-if="semantic.ran">
                  补充 {{ semantic.hard_count || 0 }} 项硬问题 · {{ semantic.soft_count || 0 }} 条建议
                  <template v-if="semantic.rejected_count">
                    · 挡回 {{ semantic.rejected_count }} 条模型误报
                  </template>
                </template>
                <template v-else>{{ semantic.skipped_reason || '未执行' }}</template>
              </span>
            </div>

            <div v-if="semantic.ran && semantic.rejected_samples?.length" class="sc-detail">
              <div class="sc-sub-title">被规则挡回的模型判断</div>
              <div v-for="(r, i) in semantic.rejected_samples" :key="i" class="sc-reject">
                <span class="sc-reject-dish">{{ r.dish }}</span>
                <span class="sc-reject-why">{{ r.reject_reason }}</span>
              </div>
            </div>

            <div v-if="semantic.suggestions?.length" class="sc-detail">
              <div class="sc-sub-title">搭配建议（不影响是否通过）</div>
              <div v-for="(s, i) in semantic.suggestions" :key="i" class="sc-sug">· {{ s }}</div>
            </div>
          </div>

          <div class="basis-grid">
            <div class="basis-block">
              <div class="bb-title">体检判定</div>
              <div v-if="riskFlags.length === 0" class="bb-empty">无明显异常</div>
              <div v-else class="bf-list">
                <div
                  v-for="(f, i) in riskFlags"
                  :key="i"
                  class="bf-item"
                  :class="'bf-' + f.level"
                >
                  <span class="bf-label">{{ f.label }}</span>
                  <span class="bf-desc">{{ f.desc }}</span>
                </div>
              </div>
            </div>

            <div class="basis-block">
              <div class="bb-title">知识库依据</div>
              <div v-if="!plan.rag_citations?.length" class="bb-empty">本次未检索到知识条目</div>
              <div v-else class="cite-list">
                <div v-for="(c, i) in plan.rag_citations" :key="i" class="cite-item">
                  <span class="cite-idx">{{ i + 1 }}</span>
                  <div>
                    <div class="cite-title">{{ c.title }}</div>
                    <div class="cite-cat">{{ c.category }}</div>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </el-tab-pane>

        <!-- ---------- Agent 轨迹 ---------- -->
        <el-tab-pane label="Agent 轨迹" name="trace">
          <!-- 多 Agent 版专有：角色之间的移交链。
               这条链回答的是"谁在什么判断下把活交给了谁"，
               而下面的轨迹只回答"每一步花了多久"。 -->
          <div v-if="handoffs.length" class="handoff-card">
            <div class="hc-title">
              <span>角色协作链</span>
              <span class="hc-sub">
                {{ handoffs.length }} 次移交
                <template v-if="rounds > 1"> · 共 {{ rounds }} 版方案</template>
              </span>
            </div>
            <div class="hc-list">
              <div v-for="(h, i) in handoffs" :key="i" class="hc-item">
                <span class="hc-no">{{ i + 1 }}</span>
                <span class="hc-from">{{ nodeLabel(h.from) }}</span>
                <span class="hc-arrow">→</span>
                <span class="hc-to">{{ nodeLabel(h.to) }}</span>
                <span class="hc-reason">{{ h.reason }}</span>
              </div>
            </div>
          </div>

          <p class="tab-hint">
            工作流每一步的实际执行记录。重试会在这里留下多轮重做痕迹。
          </p>
          <div class="trace-list">
            <div v-for="(t, i) in plan.agent_trace || []" :key="i" class="trace-item">
              <div class="tr-idx">{{ i + 1 }}</div>
              <div class="tr-body">
                <div class="tr-head">
                  <span class="tr-node">{{ nodeLabel(t.agent || t.node) }}</span>
                  <span class="tr-ms num">{{ t.ms }}ms</span>
                </div>
                <div class="tr-info">{{ t.info }}</div>
              </div>
            </div>
          </div>
        </el-tab-pane>
      </el-tabs>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  Loading, Delete, Refresh, WarningFilled, FirstAidKit, Opportunity, InfoFilled,
} from '@element-plus/icons-vue'
import api from '@/api'

const route = useRoute()
const router = useRouter()

const loading = ref(true)
const deleting = ref(false)
const plan = ref<any>(null)
// 支持 ?tab=trace 直接打开某个标签页，方便分享"看这一份的 Agent 协作过程"这种链接
const tab = ref(new URLSearchParams(location.search).get('tab') || 'week')
const activeDay = ref(1)

const days = computed<any[]>(() => plan.value?.days?.days || [])
const currentDay = computed(() => days.value.find(d => d.day === activeDay.value) || days.value[0])
const summary = computed(() => plan.value?.health_analysis?.summary)
const riskFlags = computed(() =>
  (plan.value?.health_analysis?.risk_flags || []).filter((f: any) => f.level !== 'normal'),
)

// 角色之间的移交记录：谁把活交给了谁、为什么
const handoffs = computed<any[]>(() => plan.value?.health_analysis?.agent_handoffs || [])
const rounds = computed<number>(() => plan.value?.health_analysis?.rounds || 0)

// 安全审查的两层证据。规则层一定有（本地算的），语义层可能 skipped（没配 Key）
const allergenHits = computed<any[]>(() => plan.value?.health_analysis?.allergen_hits || [])
const semantic = computed<any>(() => plan.value?.health_analysis?.semantic_review || {})
const passed = computed<boolean>(() => plan.value?.health_analysis?.summary?.passed === true)

// 顶部的「未达标」清单只放数值类问题。安全类问题（⚠️ 开头）在安全审查卡片里
// 带证据逐条展示，两边都列一遍会让同一句话在一屏里出现两次。
const otherIssues = computed<string[]>(() =>
  ((summary.value?.issues || []) as string[]).filter(i => !i.startsWith('⚠️')),
)
const safetyIssueCount = computed<number>(
  () => ((summary.value?.issues || []) as string[]).filter(i => i.startsWith('⚠️')).length,
)
const shoppingCount = computed(() => {
  const s = plan.value?.shopping_list || {}
  return Object.values(s).reduce((acc: number, arr: any) => acc + arr.length, 0)
})

const modelShort = computed(() => {
  const m = plan.value?.model_used || ''
  if (!m) return '—'
  return m.includes('rule-engine') ? '规则引擎生成' : m
})

const isSodiumOver = computed(() => {
  const limit = plan.value?.health_analysis?.nutrition_targets?.sodium_mg
  if (!limit || !currentDay.value) return false
  const total = currentDay.value.meals.reduce((s: number, m: any) => s + (m.sodium_mg || 0), 0)
  return total > limit * 1.2
})

function dayNutrient(key: string) {
  if (!currentDay.value) return 0
  return Math.round(currentDay.value.meals.reduce((s: number, m: any) => s + (m[key] || 0), 0))
}

function riskText(lv: string) {
  return { high: '高风险', medium: '中风险', low: '低风险' }[lv] || '—'
}

function nodeLabel(node: string) {
  const m: Record<string, string> = {
    intake: '档案管理员',
    analyst: '体检分析师',
    researcher: '知识检索员',
    safety_officer: '安全审查员',
    planner: '食谱规划师',
    critic: '营养质检员',
    packager: '采购汇总员',
  }
  return m[node] || node
}

function formatTime(t: string) {
  return t ? t.replace('T', ' ').slice(0, 16) : ''
}

async function load() {
  loading.value = true
  try {
    plan.value = await api.getPlanDetail(Number(route.params.id))
    // 默认显示第 1 天
    if (days.value.length) activeDay.value = days.value[0].day
  } catch (e: any) {
    ElMessage.error(e.message || '加载失败')
    plan.value = null
  } finally {
    loading.value = false
  }
}

async function handleDelete() {
  try {
    await ElMessageBox.confirm('删除后无法恢复，确定删除这份食谱？', '确认删除', {
      confirmButtonText: '删除',
      cancelButtonText: '取消',
      type: 'warning',
    })
  } catch {
    return   // 用户点了取消
  }

  deleting.value = true
  try {
    await api.deletePlan(Number(route.params.id))
    ElMessage.success('已删除')
    router.push('/meal-plan')
  } catch (e: any) {
    ElMessage.error(e.message || '删除失败')
  } finally {
    deleting.value = false
  }
}

onMounted(load)
</script>

<style scoped>
.detail-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.loading-wrap {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
  padding: 80px;
  color: var(--text-3);
  font-size: 13px;
}
.spin { animation: spin 1s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }

/* ---------------- 头部 ---------------- */
.head-card {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 20px;
  flex-wrap: wrap;
}
.head-title {
  margin: 0 0 6px;
  font-size: 19px;
  font-weight: 700;
  letter-spacing: -.3px;
}
.head-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  color: var(--text-3);
  flex-wrap: wrap;
}
.sep { color: #d8e0dc; }
.head-right { display: flex; gap: 10px; }

/* ---------------- 提示卡 ---------------- */
.flag-card { border-left: 3px solid transparent; }
.flag-card.warn { background: #fffdf8; border-left-color: var(--warn); }
.flag-card.danger { background: #fffafa; border-left-color: var(--danger); }

.fc-head {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: 13px;
  font-weight: 600;
  margin-bottom: 8px;
}
.flag-card.warn .fc-head { color: #8a6416; }
.flag-card.danger .fc-head { color: var(--danger); }
.fc-list {
  margin: 0;
  padding-left: 18px;
  font-size: 12.5px;
  color: var(--text-2);
  line-height: 1.85;
}
.fc-text {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.75;
  color: #8f3232;
}
.fc-more {
  margin-top: 6px;
  padding-top: 7px;
  border-top: 1px dashed rgba(143, 50, 50, .18);
  font-size: 12px;
  color: var(--text-2);
}

/* ---------------- Tabs ---------------- */
.tabs-card :deep(.el-tabs__item) {
  font-size: 13.5px;
  font-weight: 600;
}
.tab-hint {
  margin: 0 0 16px;
  font-size: 12px;
  color: var(--text-3);
  line-height: 1.7;
}

/* 天切换 */
.day-tabs {
  display: grid;
  grid-template-columns: repeat(7, 1fr);
  gap: 8px;
  margin-bottom: 18px;
}
.day-tab {
  text-align: center;
  padding: 9px 4px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--line);
  cursor: pointer;
  transition: all .16s;
  background: #fcfdfd;
}
.day-tab:hover { border-color: var(--brand-border); }
.day-tab.on {
  background: var(--brand-light);
  border-color: var(--brand);
}
.dt-week {
  display: block;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--text-2);
}
.day-tab.on .dt-week { color: var(--brand-dark); }
.dt-cal {
  display: block;
  font-size: 10.5px;
  color: var(--text-3);
  margin-top: 1px;
}

/* 当日摘要 */
.day-summary {
  display: flex;
  gap: 1px;
  background: var(--line);
  border-radius: var(--radius-sm);
  overflow: hidden;
  margin-bottom: 16px;
}
.ds-item {
  flex: 1;
  background: #fbfdfc;
  padding: 11px 13px;
  text-align: center;
}
.ds-item.over { background: #fffafa; }
.ds-label {
  display: block;
  font-size: 10.5px;
  color: var(--text-3);
  margin-bottom: 3px;
}
.ds-val {
  font-size: 17px;
  font-weight: 700;
  letter-spacing: -.4px;
}
.ds-val i {
  font-style: normal;
  font-size: 10px;
  font-weight: 400;
  color: var(--text-3);
  margin-left: 2px;
}
.ds-item.over .ds-val { color: var(--danger); }

/* 餐次卡 */
.meal-list {
  display: flex;
  flex-direction: column;
  gap: 11px;
}
.meal-card {
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  padding: 13px 15px;
  background: #fcfdfd;
  transition: border-color .16s, box-shadow .16s;
}
.meal-card:hover {
  border-color: var(--brand-border);
  box-shadow: var(--shadow);
}
.meal-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 9px;
}
.meal-type {
  font-size: 12px;
  font-weight: 700;
  color: var(--brand-dark);
  background: var(--brand-light);
  padding: 2px 10px;
  border-radius: 11px;
}
.meal-cal {
  font-size: 12px;
  color: var(--text-2);
  font-weight: 600;
}

.meal-dishes {
  display: flex;
  flex-wrap: wrap;
  gap: 7px;
  margin-bottom: 9px;
}
.dish {
  font-size: 13px;
  color: var(--text-1);
  font-weight: 500;
  padding: 3px 10px;
  background: #f4f8f6;
  border-radius: 6px;
}

.meal-macros {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  font-size: 11px;
  color: var(--text-3);
  padding-top: 8px;
  border-top: 1px dashed var(--line);
}
.meal-tip {
  display: flex;
  align-items: center;
  gap: 5px;
  margin-top: 8px;
  font-size: 11.5px;
  color: var(--brand-dark);
  line-height: 1.6;
}

.day-note {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: 14px;
  padding: 10px 13px;
  border-radius: var(--radius-sm);
  background: var(--info-bg);
  color: #3a6b9e;
  font-size: 12px;
}

/* 购物清单 */
.shopping-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(210px, 1fr));
  gap: 14px;
}
.shop-group {
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  overflow: hidden;
}
.sg-head {
  padding: 9px 13px;
  background: #f4f8f6;
  font-size: 12px;
  font-weight: 700;
  color: var(--brand-dark);
}
.sg-items { padding: 8px 6px; }
.shop-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 5px 8px;
  border-radius: 6px;
  font-size: 12.5px;
  transition: background .14s;
}
.shop-item:hover { background: #f8fbfa; }
.si-name { color: var(--text-2); }
.si-times {
  font-size: 11px;
  color: var(--text-3);
  background: #f2f5f4;
  padding: 0 6px;
  border-radius: 9px;
}

/* 安全审查：两层分开呈现 */
.safety-card {
  margin-bottom: 16px;
  padding: 14px 16px 12px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: #fbfdfc;
}
.sc-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 11px;
}
.sc-title { font-size: 13px; font-weight: 600; color: var(--text-1); }
.sc-badge {
  padding: 1px 8px;
  border-radius: 20px;
  font-size: 11px;
  font-weight: 500;
}
.sc-ok { background: var(--brand-light); color: var(--brand-dark); }
.sc-bad { background: var(--danger-bg); color: var(--danger); }

.sc-row {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 7px 0;
  border-top: 1px dashed var(--line);
  font-size: 12px;
}
.sc-step {
  flex: none;
  width: 46px;
  color: var(--text-3);
  font-size: 11px;
}
.sc-name { flex: none; width: 60px; font-weight: 600; color: var(--text-1); }
.sc-tag {
  flex: none;
  padding: 0 6px;
  border-radius: 4px;
  background: #eef2f0;
  color: var(--text-3);
  font-size: 10.5px;
}
.sc-result { flex: 1; color: var(--text-2); }
.sc-pass { color: var(--brand-dark); }
.sc-fail { color: var(--danger); font-weight: 500; }
.sc-skip { color: var(--text-3); }

.sc-detail {
  margin: 2px 0 6px 46px;
  padding: 8px 10px;
  border-radius: var(--radius-sm);
  background: #fff;
  border: 1px solid var(--line);
}
.sc-sub-title {
  margin-bottom: 5px;
  font-size: 11px;
  color: var(--text-3);
}
.sc-hit {
  display: flex;
  align-items: baseline;
  gap: 8px;
  padding: 3px 0;
  font-size: 11.5px;
  color: var(--text-2);
}
.sc-hit-day { flex: none; color: var(--danger); font-weight: 500; }
.sc-hit-meal { flex: none; color: var(--text-3); }
.sc-hit-body b { color: var(--danger); }
.sc-hit-ch {
  margin-left: 6px;
  padding: 0 5px;
  border-radius: 3px;
  background: var(--danger-bg);
  color: var(--danger);
  font-size: 10px;
}
.sc-reject {
  display: flex;
  gap: 8px;
  padding: 3px 0;
  font-size: 11.5px;
}
.sc-reject-dish { flex: none; color: var(--text-2); text-decoration: line-through; }
.sc-reject-why { color: var(--text-3); }
.sc-sug {
  padding: 2px 0;
  font-size: 11.5px;
  color: var(--text-2);
  line-height: 1.7;
}

/* 依据 */
.basis-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 22px;
}
.bb-title {
  font-size: 13px;
  font-weight: 700;
  margin-bottom: 11px;
  padding-bottom: 9px;
  border-bottom: 1px solid var(--line);
}
.bb-empty { font-size: 12.5px; color: var(--text-3); padding: 12px 0; }

.bf-list { display: flex; flex-direction: column; gap: 8px; }
.bf-item {
  padding: 9px 12px;
  border-radius: var(--radius-sm);
  border-left: 3px solid transparent;
  font-size: 12px;
}
.bf-danger { background: var(--danger-bg); border-left-color: var(--danger); }
.bf-warn { background: var(--warn-bg); border-left-color: var(--warn); }
.bf-label { font-weight: 600; margin-right: 7px; }
.bf-danger .bf-label { color: var(--danger); }
.bf-warn .bf-label { color: #a87213; }
.bf-desc { color: var(--text-2); }

.cite-list { display: flex; flex-direction: column; gap: 9px; }
.cite-item {
  display: flex;
  gap: 10px;
  padding: 10px 12px;
  border-radius: var(--radius-sm);
  background: #fbfdfc;
  border: 1px solid var(--line);
}
.cite-idx {
  width: 19px;
  height: 19px;
  border-radius: 50%;
  background: var(--brand-light);
  color: var(--brand-dark);
  font-size: 10.5px;
  font-weight: 700;
  display: grid;
  place-items: center;
  flex-shrink: 0;
}
.cite-title { font-size: 12.5px; font-weight: 600; line-height: 1.5; }
.cite-cat { font-size: 10.5px; color: var(--text-3); margin-top: 1px; }

/* 轨迹 */
.trace-list { display: flex; flex-direction: column; }

/* ---------- 角色协作链 ---------- */
.handoff-card {
  margin-bottom: 16px;
  padding: 13px 15px;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: #fbfdfc;
}
.hc-title {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  margin-bottom: 9px;
  font-size: 13px;
  font-weight: 600;
  color: var(--text-1);
}
.hc-sub {
  font-size: 11.5px;
  font-weight: 400;
  color: var(--text-3);
}
.hc-list { display: flex; flex-direction: column; gap: 6px; }
.hc-item {
  display: flex;
  align-items: baseline;
  gap: 6px;
  flex-wrap: wrap;
  font-size: 12px;
  line-height: 1.7;
}
.hc-no {
  width: 17px;
  flex: 0 0 17px;
  text-align: center;
  font-size: 10.5px;
  color: var(--text-3);
  border-radius: 3px;
  background: rgba(0, 0, 0, 0.035);
}
.hc-from { color: var(--text-2); }
.hc-arrow { color: var(--brand); font-weight: 700; }
.hc-to { color: var(--text-1); font-weight: 600; }
.hc-reason {
  color: var(--text-3);
  font-size: 11.5px;
}
.trace-item {
  display: flex;
  gap: 12px;
  padding: 10px 0;
  border-bottom: 1px solid #f4f6f5;
}
.trace-item:last-child { border-bottom: none; }
.tr-idx {
  width: 22px;
  height: 22px;
  border-radius: 50%;
  background: #f2f5f4;
  color: var(--text-3);
  font-size: 10.5px;
  font-weight: 600;
  display: grid;
  place-items: center;
  flex-shrink: 0;
}
.tr-body { flex: 1; min-width: 0; }
.tr-head {
  display: flex;
  align-items: center;
  gap: 9px;
}
.tr-node { font-size: 12.5px; font-weight: 600; }
.tr-ms {
  font-size: 10.5px;
  color: var(--text-3);
  background: #f4f7f6;
  padding: 0 5px;
  border-radius: 3px;
}
.tr-info { font-size: 11.5px; color: var(--text-3); line-height: 1.6; margin-top: 1px; }

@media (max-width: 1000px) {
  .basis-grid { grid-template-columns: 1fr; }
  .day-tabs { grid-template-columns: repeat(4, 1fr); }
  .day-summary { flex-wrap: wrap; }
  .ds-item { flex: 1 0 33%; }
}
</style>
