<template>
  <div class="dashboard">
    <!-- 没有体检数据时先引导，不要上来就显示一堆 0 和空图表 -->
    <div v-if="!analysis" class="card empty-state fade-up">
      <div class="empty-icon">🩺</div>
      <h3>还没有体检数据</h3>
      <p>录入一次体检报告，系统才能根据你的实际指标计算营养目标、排除禁忌食物。</p>
      <el-button type="primary" size="large" @click="$router.push('/health')">
        去录入体检报告
      </el-button>
    </div>

    <template v-else>
      <!-- ============ 四张核心指标卡 ============ -->
      <div class="metric-row fade-up">
        <div class="metric-card">
          <div class="m-top">
            <span class="m-label">BMI 体质指数</span>
            <span class="m-tag" :class="bmiTagClass">{{ analysis.bmi_level }}</span>
          </div>
          <div class="m-value num">{{ analysis.bmi ?? '—' }}</div>
          <div class="m-foot">正常区间 18.5 – 23.9</div>
          <!-- 用一条刻度条直观显示位置，比纯数字好懂 -->
          <div class="bmi-track">
            <div class="bmi-zone z1" /><div class="bmi-zone z2" /><div class="bmi-zone z3" /><div class="bmi-zone z4" />
            <div v-if="analysis.bmi" class="bmi-pointer" :style="{ left: bmiPos + '%' }" />
          </div>
        </div>

        <div class="metric-card">
          <div class="m-top">
            <span class="m-label">健康风险等级</span>
          </div>
          <div class="m-value" :class="'lv-' + analysis.risk_level">{{ riskText }}</div>
          <div class="m-foot">
            共 {{ abnormal.length }} 项指标需要关注
          </div>
          <div class="risk-bars">
            <i v-for="i in 3" :key="i" :class="{ on: i <= riskScore }" />
          </div>
        </div>

        <div class="metric-card">
          <div class="m-top">
            <span class="m-label">每日目标热量</span>
          </div>
          <div class="m-value num">{{ analysis.target_calories ?? '—' }}<span class="m-unit">kcal</span></div>
          <div class="m-foot">
            基础代谢 {{ analysis.bmr ?? '—' }} · 总消耗 {{ analysis.tdee ?? '—' }}
          </div>
        </div>

        <div class="metric-card">
          <div class="m-top">
            <span class="m-label">每日钠上限</span>
          </div>
          <div class="m-value num">{{ analysis.nutrition_targets?.sodium_mg ?? '—' }}<span class="m-unit">mg</span></div>
          <div class="m-foot">
            约 {{ saltGram }} g 食盐 · {{ sodiumNote }}
          </div>
        </div>
      </div>

      <!-- ============ 就医提醒 ============ -->
      <div v-if="analysis.need_medical_advice" class="alert-strip fade-up">
        <el-icon :size="17"><WarningFilled /></el-icon>
        <div>
          <b>建议尽早就医</b>
          <span>部分指标已超出单靠饮食可调整的范围，食谱仅作辅助参考，不能替代诊疗。</span>
        </div>
      </div>

      <!-- ============ 主体两栏 ============ -->
      <div class="main-grid fade-up">
        <!-- 左：异常指标 -->
        <div class="card card-pad">
          <div class="card-title">
            <span>指标解读</span>
            <span class="sub">按严重程度排序 · 点击可看建议</span>
          </div>

          <div v-if="abnormal.length === 0" class="all-good">
            <div class="good-icon">✓</div>
            <div>
              <div class="good-title">各项指标均在正常范围</div>
              <div class="good-desc">保持现在的饮食结构，继续规律作息即可。</div>
            </div>
          </div>

          <div v-else class="flag-list">
            <div
              v-for="(f, i) in sortedFlags"
              :key="f.key + i"
              class="flag-item"
              :class="'flag-' + f.level"
            >
              <div class="flag-head">
                <span class="flag-dot" />
                <span class="flag-label">{{ f.label }}</span>
                <span class="flag-value num">{{ f.value }}</span>
                <span class="flag-level">{{ levelText(f.level) }}</span>
              </div>
              <div class="flag-desc">{{ f.desc }}</div>
              <div v-if="f.advice" class="flag-advice">
                <el-icon :size="13"><Opportunity /></el-icon>{{ f.advice }}
              </div>
            </div>
          </div>

          <div v-if="analysis.forbidden_foods?.length" class="forbidden">
            <div class="forbidden-title">
              <el-icon :size="14"><CircleClose /></el-icon>
              按你的指标，这些食物建议避开
            </div>
            <div class="tag-wrap">
              <el-tag
                v-for="f in analysis.forbidden_foods.slice(0, 18)"
                :key="f"
                type="danger"
                effect="plain"
                size="small"
              >
                {{ f }}
              </el-tag>
              <el-tag v-if="analysis.forbidden_foods.length > 18" size="small" effect="plain">
                +{{ analysis.forbidden_foods.length - 18 }}
              </el-tag>
            </div>
          </div>
        </div>

        <!-- 右：营养配比 + 快捷入口 -->
        <div class="side-col">
          <div class="card card-pad">
            <div class="card-title">
              <span>每日营养配比</span>
              <span class="sub">按目标热量计算</span>
            </div>
            <div ref="chartRef" class="donut"></div>
            <div class="legend">
              <div v-for="l in legend" :key="l.name" class="legend-item">
                <span class="legend-dot" :style="{ background: l.color }" />
                <span class="legend-name">{{ l.name }}</span>
                <span class="legend-val num">{{ l.value }}g</span>
              </div>
            </div>
            <div class="donut-note">环形按热量占比切分（蛋白 4 / 脂肪 9 / 碳水 4 kcal 每克折算）</div>
          </div>

          <div class="card card-pad quick-card">
            <div class="card-title"><span>接下来做什么</span></div>
            <div class="quick-list">
              <div class="quick-item" @click="$router.push('/meal-plan')">
                <div class="q-icon">🍽️</div>
                <div class="q-text">
                  <div class="q-title">生成七天食谱</div>
                  <div class="q-desc">Agent 会走 7 个节点帮你配好</div>
                </div>
                <el-icon class="q-arrow"><ArrowRight /></el-icon>
              </div>
              <div class="quick-item" @click="$router.push('/chat')">
                <div class="q-icon">💬</div>
                <div class="q-text">
                  <div class="q-title">问问营养师</div>
                  <div class="q-desc">对指标有疑问可以直接问</div>
                </div>
                <el-icon class="q-arrow"><ArrowRight /></el-icon>
              </div>
              <div class="quick-item" @click="$router.push('/preferences')">
                <div class="q-icon">⚙️</div>
                <div class="q-text">
                  <div class="q-title">设置口味偏好</div>
                  <div class="q-desc">忌口和过敏原会让食谱更合适</div>
                </div>
                <el-icon class="q-arrow"><ArrowRight /></el-icon>
              </div>
            </div>
          </div>
        </div>
      </div>

      <!-- ============ 历史食谱 ============ -->
      <div v-if="plans.length" class="card card-pad fade-up">
        <div class="card-title">
          <span>历史食谱</span>
          <span class="sub">最近 {{ plans.length }} 份</span>
        </div>
        <div class="plan-list">
          <div
            v-for="p in plans.slice(0, 5)"
            :key="p.id"
            class="plan-item"
            @click="$router.push(`/meal-plan/${p.id}`)"
          >
            <div class="p-main">
              <div class="p-name">{{ p.plan_name }}</div>
              <div class="p-meta">
                {{ formatTime(p.created_at) }}
                <span v-if="p.retry_count > 1"> · 重试 {{ p.retry_count - 1 }} 次</span>
              </div>
            </div>
            <span class="risk-badge" :class="'risk-' + (p.risk_level || 'low')">
              {{ { high: '高风险', medium: '中风险', low: '低风险' }[p.risk_level as string] || '—' }}
            </span>
            <el-icon class="p-arrow"><ArrowRight /></el-icon>
          </div>
        </div>
      </div>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import {
  WarningFilled, Opportunity, CircleClose, ArrowRight,
} from '@element-plus/icons-vue'
import * as echarts from 'echarts'
import { useUserStore } from '@/stores/user'
import api from '@/api'

const store = useUserStore()
const analysis = computed(() => store.analysis)

const plans = ref<any[]>([])
const chartRef = ref<HTMLElement>()
let chart: echarts.ECharts | null = null

const abnormal = computed(() =>
  (analysis.value?.risk_flags || []).filter(f => f.level !== 'normal'),
)

// 排序：danger 在前，warn 在后。用户打开页面第一眼该看到最严重的
const sortedFlags = computed(() => {
  const order: Record<string, number> = { danger: 0, warn: 1, normal: 2 }
  return [...abnormal.value].sort((a, b) => order[a.level] - order[b.level])
})

const riskScore = computed(() => ({ high: 3, medium: 2, low: 1 }[analysis.value?.risk_level || 'low'] || 1))
const riskText = computed(() => ({ high: '偏高', medium: '中等', low: '较低' }[analysis.value?.risk_level || 'low'] || '未知'))

const bmiTagClass = computed(() => {
  const b = analysis.value?.bmi
  if (!b) return ''
  if (b < 18.5) return 'tag-warn'
  if (b < 24) return 'tag-ok'
  return 'tag-warn'
})

// BMI 指针位置：把 15~35 映射到 0~100%，超出范围的截断在两端
const bmiPos = computed(() => {
  const b = analysis.value?.bmi || 22
  return Math.min(100, Math.max(0, ((b - 15) / 20) * 100))
})

const saltGram = computed(() => {
  const mg = analysis.value?.nutrition_targets?.sodium_mg || 2000
  // 钠 mg -> 食盐 g：1g 盐约含 400mg 钠，所以 2.5 倍换算
  return ((mg / 1000) * 2.5).toFixed(1)
})

const sodiumNote = computed(() => {
  const mg = analysis.value?.nutrition_targets?.sodium_mg || 2000
  return mg <= 1500 ? '高血压严格限盐标准' : '一般人群建议值'
})

const legend = computed(() => {
  const t = analysis.value?.nutrition_targets || {}
  const cal = { protein: (t.protein_g || 0) * 4, fat: (t.fat_g || 0) * 9, carbs: (t.carbs_g || 0) * 4 }
  return [
    { name: '蛋白质', value: t.protein_g || 0, color: '#2f9e6e', kcal: cal.protein },
    { name: '脂肪', value: t.fat_g || 0, color: '#e8b44a', kcal: cal.fat },
    { name: '碳水', value: t.carbs_g || 0, color: '#5b8fd6', kcal: cal.carbs },
  ]
})

function levelText(lv: string) {
  return { danger: '需重视', warn: '需关注', normal: '正常' }[lv] || lv
}

function formatTime(t: string) {
  if (!t) return ''
  return t.replace('T', ' ').slice(0, 16)
}

function renderChart() {
  if (!chartRef.value) return
  if (!chart) chart = echarts.init(chartRef.value)

  // 环按「三大营养素提供的热量」切，而不是按克数切。
  // 按克数切会误导：脂肪 1g = 9kcal，跟蛋白 1g = 4kcal 视觉上等价但热量差一倍多。
  const data = legend.value.map(l => ({
    name: l.name,
    value: l.kcal,
    grams: l.value,
    itemStyle: { color: l.color, borderRadius: 4 },
  }))
  // 中心显示权威的目标热量（跟顶部指标卡同源），避免出现两个不同的总热量数字
  const centerKcal = Math.round(analysis.value?.target_calories || 0)

  chart.setOption({
    tooltip: {
      trigger: 'item',
      formatter: (p: any) => `${p.name} ${p.data.grams}g<br/>${Math.round(p.value)} kcal · 占比 ${p.percent}%`,
      backgroundColor: 'rgba(28,43,38,.92)',
      borderWidth: 0,
      textStyle: { color: '#fff', fontSize: 12 },
    },
    series: [{
      type: 'pie',
      radius: ['62%', '86%'],
      center: ['50%', '50%'],
      avoidLabelOverlap: false,
      label: {
        show: true,
        position: 'center',
        // 换行必须写在两个 rich 片段之间，写在 {b|...} 大括号内部 ECharts 不会解析
        formatter: `{a|${centerKcal}}\n{b|kcal}`,
        rich: {
          a: { fontSize: 26, fontWeight: 700, color: '#1c2b26', lineHeight: 34 },
          b: { fontSize: 11, color: '#8a9a93' },
        },
      },
      emphasis: { label: { show: true }, scale: false },
      labelLine: { show: false },
      data,
    }],
  })
}

async function loadPlans() {
  if (!store.userId) return
  try {
    plans.value = await api.listPlans(store.userId)
  } catch {
    plans.value = []
  }
}

// 数据到位后再画图。直接 onMounted 画会因为 analysis 是异步来的而画出空环
watch(analysis, async () => {
  await nextTick()
  renderChart()
}, { immediate: true })

function onResize() { chart?.resize() }

onMounted(async () => {
  await store.fetchAnalysis()
  await loadPlans()
  await nextTick()
  renderChart()
  window.addEventListener('resize', onResize)
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', onResize)
  chart?.dispose()
  chart = null
})
</script>

<style scoped>
.dashboard {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

/* ---------------- 空状态 ---------------- */
.empty-state {
  padding: 70px 40px;
  text-align: center;
}
.empty-icon { font-size: 44px; margin-bottom: 14px; }
.empty-state h3 { margin: 0 0 8px; font-size: 18px; }
.empty-state p {
  margin: 0 auto 22px;
  max-width: 420px;
  color: var(--text-3);
  font-size: 13px;
  line-height: 1.75;
}

/* ---------------- 指标卡 ---------------- */
.metric-row {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 14px;
}
.metric-card {
  background: #fff;
  border: 1px solid var(--line);
  border-radius: var(--radius);
  padding: 17px 18px 15px;
  box-shadow: var(--shadow);
  transition: box-shadow .2s, transform .2s;
}
.metric-card:hover {
  box-shadow: var(--shadow-hover);
  transform: translateY(-1px);
}
.m-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 9px;
}
.m-label {
  font-size: 12px;
  color: var(--text-3);
}
.m-tag {
  font-size: 10.5px;
  padding: 1px 7px;
  border-radius: 10px;
  font-weight: 600;
}
.tag-ok { background: var(--brand-light); color: var(--brand-dark); }
.tag-warn { background: var(--warn-bg); color: var(--warn); }

.m-value {
  font-size: 27px;
  font-weight: 700;
  letter-spacing: -1px;
  line-height: 1.2;
}
.m-unit {
  font-size: 12px;
  font-weight: 400;
  color: var(--text-3);
  margin-left: 3px;
  letter-spacing: 0;
}
.lv-high { color: var(--danger); }
.lv-medium { color: var(--warn); }
.lv-low { color: var(--brand); }

.m-foot {
  font-size: 11px;
  color: var(--text-3);
  margin-top: 5px;
}

/* BMI 刻度条 */
.bmi-track {
  position: relative;
  display: flex;
  height: 5px;
  border-radius: 3px;
  overflow: visible;
  margin-top: 11px;
  gap: 2px;
}
.bmi-zone { height: 100%; border-radius: 2px; }
.z1 { flex: 3.5; background: #cfe6f5; }
.z2 { flex: 5.4; background: #c9e8d8; }
.z3 { flex: 4; background: #f6e0b8; }
.z4 { flex: 7; background: #f3cdcd; }
.bmi-pointer {
  position: absolute;
  top: 50%;
  width: 9px;
  height: 9px;
  border-radius: 50%;
  background: #fff;
  border: 2px solid var(--text-1);
  transform: translate(-50%, -50%);
  transition: left .4s cubic-bezier(.22,.61,.36,1);
}

.risk-bars {
  display: flex;
  gap: 4px;
  margin-top: 12px;
}
.risk-bars i {
  flex: 1;
  height: 5px;
  border-radius: 3px;
  background: #eceeed;
}
.risk-bars i.on { background: var(--danger); }
.risk-bars i.on:nth-child(1) { background: var(--warn); }
.risk-bars i.on:nth-child(2) { background: #e8a04a; }

/* ---------------- 提醒条 ---------------- */
.alert-strip {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 13px 16px;
  border-radius: var(--radius-sm);
  background: var(--danger-bg);
  border: 1px solid #f6d5d5;
  color: #8f3232;
}
.alert-strip b {
  display: block;
  font-size: 13px;
  margin-bottom: 2px;
}
.alert-strip span {
  font-size: 12.5px;
  line-height: 1.6;
  color: #a55252;
}

/* ---------------- 两栏 ---------------- */
.main-grid {
  display: grid;
  grid-template-columns: 1.55fr 1fr;
  gap: 16px;
  align-items: start;
}

.side-col {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

/* 指标清单 */
.flag-list {
  display: flex;
  flex-direction: column;
  gap: 9px;
}
.flag-item {
  padding: 12px 14px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--line);
  background: #fcfdfd;
  border-left: 3px solid transparent;
  transition: background .16s;
}
.flag-item:hover { background: #f8fbfa; }
.flag-danger { border-left-color: var(--danger); background: #fffafa; }
.flag-warn { border-left-color: var(--warn); background: #fffdf8; }

.flag-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 4px;
}
.flag-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  flex-shrink: 0;
}
.flag-danger .flag-dot { background: var(--danger); }
.flag-warn .flag-dot { background: var(--warn); }
.flag-label {
  font-size: 13px;
  font-weight: 600;
}
.flag-value {
  font-size: 12px;
  color: var(--text-2);
  background: #f1f4f3;
  padding: 0 6px;
  border-radius: 4px;
}
.flag-level {
  margin-left: auto;
  font-size: 10.5px;
  font-weight: 600;
}
.flag-danger .flag-level { color: var(--danger); }
.flag-warn .flag-level { color: var(--warn); }

.flag-desc {
  font-size: 12.5px;
  color: var(--text-2);
  line-height: 1.6;
}
.flag-advice {
  display: flex;
  align-items: center;
  gap: 5px;
  margin-top: 6px;
  font-size: 11.5px;
  color: var(--brand-dark);
}

.all-good {
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 22px;
  background: #f6fbf8;
  border-radius: var(--radius-sm);
}
.good-icon {
  width: 40px;
  height: 40px;
  border-radius: 50%;
  background: var(--brand);
  color: #fff;
  display: grid;
  place-items: center;
  font-size: 20px;
  font-weight: 700;
}
.good-title { font-size: 14px; font-weight: 600; margin-bottom: 3px; }
.good-desc { font-size: 12.5px; color: var(--text-3); }

.forbidden {
  margin-top: 18px;
  padding-top: 16px;
  border-top: 1px dashed var(--line);
}
.forbidden-title {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--danger);
  margin-bottom: 10px;
}
.tag-wrap {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

/* 环形图 */
.donut {
  width: 100%;
  height: 172px;
  margin: -6px 0 4px;
}
.legend {
  display: flex;
  flex-direction: column;
  gap: 7px;
  padding-top: 12px;
  border-top: 1px solid var(--line);
}
.donut-note {
  margin-top: 10px;
  font-size: 10.5px;
  line-height: 1.6;
  color: var(--text-3);
}
.legend-item {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12.5px;
}
.legend-dot {
  width: 8px;
  height: 8px;
  border-radius: 2px;
}
.legend-name { color: var(--text-2); flex: 1; }
.legend-val { font-weight: 600; color: var(--text-1); }

/* 快捷入口 */
.quick-card .card-title { margin-bottom: 6px; padding-bottom: 12px; }
.quick-list { display: flex; flex-direction: column; }
.quick-item {
  display: flex;
  align-items: center;
  gap: 11px;
  padding: 11px 8px;
  border-radius: var(--radius-sm);
  cursor: pointer;
  transition: background .15s;
}
.quick-item:hover { background: #f4f9f7; }
.q-icon {
  width: 32px;
  height: 32px;
  border-radius: 9px;
  background: #f1f6f4;
  display: grid;
  place-items: center;
  font-size: 15px;
  flex-shrink: 0;
}
.q-text { flex: 1; min-width: 0; }
.q-title { font-size: 13px; font-weight: 600; }
.q-desc { font-size: 11.5px; color: var(--text-3); }
.q-arrow { color: var(--text-3); font-size: 13px; }

/* 历史食谱 */
.plan-list { display: flex; flex-direction: column; }
.plan-item {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 12px 10px;
  border-radius: var(--radius-sm);
  cursor: pointer;
  border-bottom: 1px solid #f4f6f5;
  transition: background .15s;
}
.plan-item:last-child { border-bottom: none; }
.plan-item:hover { background: #f8fbfa; }
.p-main { flex: 1; min-width: 0; }
.p-name { font-size: 13px; font-weight: 600; }
.p-meta { font-size: 11.5px; color: var(--text-3); margin-top: 2px; }
.p-arrow { color: var(--text-3); font-size: 13px; }

@media (max-width: 1280px) {
  .metric-row { grid-template-columns: repeat(2, 1fr); }
  .main-grid { grid-template-columns: 1fr; }
}
</style>
