<template>
  <div class="health-page">
    <!-- ============ 左：录入表单 ============ -->
    <div class="card card-pad form-card">
      <div class="card-title">
        <span>录入体检报告</span>
        <span class="sub">只填你有的项目，没检测的留空即可</span>
      </div>

      <el-form :model="form" label-position="top">
        <el-form-item label="报告名称">
          <el-input v-model="form.report_name" placeholder="如：2026 年度体检" />
        </el-form-item>

        <!-- 每个分组下面标注参考范围，用户自己就能看出数值高不高 -->
        <div v-for="group in groups" :key="group.title" class="field-group">
          <div class="group-head">
            <span class="group-title">{{ group.icon }} {{ group.title }}</span>
            <span class="group-hint">{{ group.hint }}</span>
          </div>

          <div class="field-grid">
            <div v-for="f in group.fields" :key="f.key" class="field-item">
              <div class="f-label">
                {{ f.label }}
                <span class="f-range">{{ f.range }}</span>
              </div>
              <el-input-number
                v-model="(form as any)[f.key]"
                :min="0"
                :max="f.max"
                :precision="f.int ? 0 : 1"
                :step="f.int ? 1 : 0.1"
                controls-position="right"
                placeholder="未检测"
                style="width: 100%"
              />
              <div class="f-unit">{{ f.unit }}</div>
            </div>
          </div>
        </div>

        <el-form-item label="备注">
          <el-input v-model="form.notes" type="textarea" :rows="2" placeholder="医生建议、其他异常项等（可选）" />
        </el-form-item>

        <div class="form-actions">
          <el-button @click="resetForm">清空</el-button>
          <el-button type="primary" :loading="saving" @click="handleSubmit">
            保存并重新分析
          </el-button>
        </div>
      </el-form>
    </div>

    <!-- ============ 右：历史 + 实时预判 ============ -->
    <div class="side-col">
      <!-- 填的时候就能看到风险预判，不用等提交 -->
      <div class="card card-pad preview-card">
        <div class="card-title">
          <span>即时判读</span>
          <span class="sub">按你当前填的值</span>
        </div>
        <div v-if="previewFlags.length === 0" class="preview-empty">
          填几个关键指标后，这里会实时显示判读结果
        </div>
        <div v-else class="preview-list">
          <div
            v-for="(p, i) in previewFlags"
            :key="i"
            class="preview-item"
            :class="'pv-' + p.level"
          >
            <span class="pv-label">{{ p.label }}</span>
            <span class="pv-desc">{{ p.desc }}</span>
          </div>
        </div>
        <div v-if="previewTip" class="preview-tip">{{ previewTip }}</div>
      </div>

      <div class="card card-pad">
        <div class="card-title">
          <span>历史记录</span>
          <span class="sub">{{ reports.length }} 份</span>
        </div>
        <div v-if="reports.length === 0" class="empty-hint">还没有录入任何报告</div>
        <div v-else class="history-list">
          <div v-for="r in reports" :key="r.id" class="history-item">
            <div class="h-main">
              <div class="h-name">{{ r.report_name }}</div>
              <div class="h-time">{{ formatTime(r.created_at) }}</div>
            </div>
            <el-popconfirm title="删除这份报告？" confirm-button-text="删除" cancel-button-text="取消" @confirm="handleDelete(r.id)">
              <template #reference>
                <el-icon class="h-del"><Delete /></el-icon>
              </template>
            </el-popconfirm>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { Delete } from '@element-plus/icons-vue'
import api from '@/api'
import { useUserStore } from '@/stores/user'
import { analyzeHealthLocal } from '@/utils/nutritionRules'

const store = useUserStore()
const saving = ref(false)
const reports = ref<any[]>([])

/**
 * 表单初始值全部为 null 而不是 0。
 * 为什么这很重要：0 是一个"有意义的检测值"，会被当成异常数据参与计算；
 * null 才是"未检测"。如果默认填 0，用户只填了三项，
 * 剩下十几个 0 会全部被判成"严重偏低"，分析结果完全失真。
 */
const form = reactive<Record<string, any>>({
  report_name: '体检报告',
  fasting_glucose: null, postprandial_glucose: null,
  total_cholesterol: null, triglycerides: null,
  hdl_cholesterol: null, ldl_cholesterol: null,
  systolic_bp: null, diastolic_bp: null,
  uric_acid: null, creatinine: null, bun: null,
  alt: null, ast: null, hemoglobin: null,
  notes: '',
})

/**
 * 字段定义的类型。
 *
 * 为什么要显式写出来，而不是让 TS 自己推断：
 * 数组里有的项带 int、有的不带，TS 会推断成"两个不同形状的联合类型"，
 * 于是 f.int 在其中一个分支上就是"属性不存在"。
 * 声明成可选字段（int?: boolean）之后，访问它就合法了。
 */
interface FieldDef {
  key: string
  label: string
  unit: string
  range: string
  max: number
  int?: boolean
}
interface GroupDef {
  title: string
  icon: string
  hint: string
  fields: FieldDef[]
}

const groups: GroupDef[] = [
  {
    title: '血糖', icon: '🩸', hint: '糖尿病前期从这里能最早看出来',
    fields: [
      { key: 'fasting_glucose', label: '空腹血糖', unit: 'mmol/L', range: '3.9 – 6.1', max: 50 },
      { key: 'postprandial_glucose', label: '餐后 2h 血糖', unit: 'mmol/L', range: '< 7.8', max: 50 },
    ],
  },
  {
    title: '血脂', icon: '🧈', hint: '甘油三酯对酒精和糖最敏感',
    fields: [
      { key: 'total_cholesterol', label: '总胆固醇', unit: 'mmol/L', range: '< 5.2', max: 30 },
      { key: 'triglycerides', label: '甘油三酯', unit: 'mmol/L', range: '< 1.7', max: 50 },
      { key: 'hdl_cholesterol', label: '高密度脂蛋白', unit: 'mmol/L', range: '> 1.0', max: 10 },
      { key: 'ldl_cholesterol', label: '低密度脂蛋白', unit: 'mmol/L', range: '< 3.4', max: 20 },
    ],
  },
  {
    title: '血压', icon: '💓', hint: '收缩压/舒张压任一超标即算异常',
    fields: [
      { key: 'systolic_bp', label: '收缩压（高压）', unit: 'mmHg', range: '< 120', max: 300, int: true },
      { key: 'diastolic_bp', label: '舒张压（低压）', unit: 'mmHg', range: '< 80', max: 200, int: true },
    ],
  },
  {
    title: '肾功能与尿酸', icon: '🫘', hint: '尿酸切点男女不同（男 420 / 女 360）',
    fields: [
      { key: 'uric_acid', label: '尿酸', unit: 'μmol/L', range: '男 < 420', max: 2000 },
      { key: 'creatinine', label: '肌酐', unit: 'μmol/L', range: '44 – 106', max: 3000 },
      { key: 'bun', label: '尿素氮', unit: 'mmol/L', range: '2.9 – 8.2', max: 100 },
    ],
  },
  {
    title: '肝功能与血常规', icon: '🧪', hint: '脂肪肝和贫血的初筛线索',
    fields: [
      { key: 'alt', label: '谷丙转氨酶 ALT', unit: 'U/L', range: '< 40', max: 5000 },
      { key: 'ast', label: '谷草转氨酶 AST', unit: 'U/L', range: '< 40', max: 5000 },
      { key: 'hemoglobin', label: '血红蛋白', unit: 'g/L', range: '男 130+', max: 300 },
    ],
  },
]

// 即时判读：直接用前端的规则副本算，不发请求。
// 为什么前端也要有一份规则：用户改一个数字就发一次请求太浪费，
// 而且输入过程中就会有大量"半填完"的无效状态。本地算最快。
const previewFlags = computed(() => {
  const filled = Object.entries(form).filter(
    ([k, v]) => v !== null && v !== undefined && v !== '' && !['report_name', 'notes'].includes(k),
  )
  if (filled.length === 0) return []

  const result = analyzeHealthLocal(
    { ...form },
    { gender: store.user?.gender, age: store.user?.age,
      height_cm: store.user?.height_cm, weight_kg: store.user?.weight_kg },
  )
  return (result.risk_flags || []).filter((f: any) => f.level !== 'normal').slice(0, 6)
})

const previewTip = computed(() => {
  const n = previewFlags.value.filter((f: any) => f.level === 'danger').length
  if (n >= 2) return '⚠️ 有 2 项以上指标达到需要就医的范围，建议尽快就诊'
  if (n === 1) return '有 1 项指标明显异常，建议复查确认'
  return ''
})

function formatTime(t: string) {
  return t ? t.replace('T', ' ').slice(0, 16) : ''
}

function resetForm() {
  for (const k of Object.keys(form)) {
    if (k === 'report_name') form[k] = '体检报告'
    else if (k === 'notes') form[k] = ''
    else form[k] = null
  }
}

async function handleSubmit() {
  if (!store.userId) return

  // 至少要填一项，否则入库的是一份空报告，分析出来全是"未知"
  const filled = Object.keys(form).filter(
    k => !['report_name', 'notes'].includes(k) && form[k] !== null && form[k] !== undefined,
  )
  if (filled.length === 0) {
    ElMessage.warning('请至少填写一项体检指标')
    return
  }

  saving.value = true
  try {
    await api.createReport(store.userId, { ...form })
    ElMessage.success('已保存，分析结果已更新')
    await loadReports()
    await store.fetchAnalysis()
    resetForm()
  } catch (e: any) {
    ElMessage.error(e.message || '保存失败')
  } finally {
    saving.value = false
  }
}

async function handleDelete(id: number) {
  try {
    await api.deleteReport(id)
    ElMessage.success('已删除')
    await loadReports()
    // 删掉最新那份后，控制台展示的分析结果也要跟着重算，否则会停在旧数据上
    await store.fetchAnalysis()
  } catch (e: any) {
    ElMessage.error(e.message || '删除失败')
  }
}

async function loadReports() {
  if (!store.userId) return
  try {
    reports.value = await api.listReports(store.userId)
  } catch {
    reports.value = []
  }
}

onMounted(async () => {
  await loadReports()
})
</script>

<style scoped>
.health-page {
  display: grid;
  grid-template-columns: 1.5fr 1fr;
  gap: 16px;
  align-items: start;
}

.form-card { padding-bottom: 22px; }

.field-group {
  margin-bottom: 6px;
  padding: 14px 0 4px;
  border-top: 1px dashed var(--line);
}
.field-group:first-of-type { border-top: none; padding-top: 0; }

.group-head {
  display: flex;
  align-items: baseline;
  gap: 10px;
  margin-bottom: 11px;
}
.group-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--text-1);
}
.group-hint {
  font-size: 11.5px;
  color: var(--text-3);
}

.field-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(168px, 1fr));
  gap: 2px 16px;
}

.field-item { margin-bottom: 12px; }
.f-label {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  font-size: 12px;
  color: var(--text-2);
  margin-bottom: 5px;
}
.f-range {
  font-size: 10.5px;
  color: var(--text-3);
  background: #f4f7f6;
  padding: 0 5px;
  border-radius: 4px;
}
.f-unit {
  font-size: 10.5px;
  color: var(--text-3);
  margin-top: 3px;
}

.form-actions {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  padding-top: 14px;
  border-top: 1px solid var(--line);
  margin-top: 8px;
}

/* ---------------- 右侧 ---------------- */
.side-col {
  display: flex;
  flex-direction: column;
  gap: 16px;
  position: sticky;
  top: 0;
}

.preview-card { min-height: 160px; }

.preview-empty {
  font-size: 12.5px;
  color: var(--text-3);
  padding: 18px 0;
  text-align: center;
  line-height: 1.7;
}

.preview-list { display: flex; flex-direction: column; gap: 8px; }
.preview-item {
  padding: 8px 11px;
  border-radius: var(--radius-sm);
  font-size: 12px;
  border-left: 3px solid transparent;
}
.pv-danger { background: var(--danger-bg); border-left-color: var(--danger); }
.pv-warn { background: var(--warn-bg); border-left-color: var(--warn); }
.pv-label {
  font-weight: 600;
  display: block;
  margin-bottom: 1px;
}
.pv-danger .pv-label { color: var(--danger); }
.pv-warn .pv-label { color: #a87213; }
.pv-desc { color: var(--text-2); line-height: 1.55; }

.preview-tip {
  margin-top: 12px;
  padding-top: 11px;
  border-top: 1px dashed var(--line);
  font-size: 11.5px;
  color: var(--danger);
  line-height: 1.6;
}

.empty-hint {
  font-size: 12.5px;
  color: var(--text-3);
  text-align: center;
  padding: 22px 0;
}

.history-list { display: flex; flex-direction: column; }
.history-item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 4px;
  border-bottom: 1px solid #f4f6f5;
}
.history-item:last-child { border-bottom: none; }
.h-main { flex: 1; min-width: 0; }
.h-name {
  font-size: 12.5px;
  font-weight: 600;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.h-time { font-size: 11px; color: var(--text-3); }
.h-del {
  cursor: pointer;
  color: var(--text-3);
  font-size: 14px;
  transition: color .15s;
}
.h-del:hover { color: var(--danger); }

:deep(.el-form-item__label) {
  font-size: 12.5px;
  color: var(--text-2);
  padding-bottom: 4px;
}

@media (max-width: 1200px) {
  .health-page { grid-template-columns: 1fr; }
  .side-col { position: static; }
}
</style>
