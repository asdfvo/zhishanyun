<template>
  <div class="pref-page">
    <div class="card card-pad main-card">
      <div class="card-title">
        <span>口味与烹饪偏好</span>
        <span class="sub">这些设置会直接影响食谱的选菜和做法</span>
      </div>

      <!-- 过敏原放在最前面，因为它不是"偏好"而是安全红线 -->
      <section class="section allergy-section">
        <div class="sec-head">
          <span class="sec-title">
            过敏原
            <span class="sec-badge">安全红线</span>
          </span>
          <span class="sec-desc">填了之后 Agent 会强制排除，不合格的食谱会被打回重做</span>
        </div>
        <el-select
          v-model="form.allergies"
          multiple
          filterable
          allow-create
          default-first-option
          placeholder="选择或输入你过敏的食物，回车添加"
          style="width: 100%"
        >
          <el-option v-for="a in allergyOptions" :key="a" :label="a" :value="a" />
        </el-select>
      </section>

      <!-- 口味 -->
      <section class="section">
        <div class="sec-head">
          <span class="sec-title">喜欢的口味</span>
          <span class="sec-desc">可多选</span>
        </div>
        <el-checkbox-group v-model="form.preferred_flavors" class="chip-group">
          <el-checkbox-button v-for="f in flavorOptions" :key="f" :value="f">{{ f }}</el-checkbox-button>
        </el-checkbox-group>
      </section>

      <!-- 菜系 -->
      <section class="section">
        <div class="sec-head">
          <span class="sec-title">偏好菜系</span>
          <span class="sec-desc">会影响家常菜的选型倾向</span>
        </div>
        <el-checkbox-group v-model="form.preferred_cuisines" class="chip-group">
          <el-checkbox-button v-for="c in cuisineOptions" :key="c" :value="c">{{ c }}</el-checkbox-button>
        </el-checkbox-group>
      </section>

      <!-- 忌口 -->
      <section class="section">
        <div class="sec-head">
          <span class="sec-title">不爱吃的食材</span>
          <span class="sec-desc">系统会尽量避开，但不如过敏原那么严格</span>
        </div>
        <el-select
          v-model="form.disliked_foods"
          multiple
          filterable
          allow-create
          default-first-option
          placeholder="选择或输入，回车添加"
          style="width: 100%"
        >
          <el-option v-for="d in dislikeOptions" :key="d" :label="d" :value="d" />
        </el-select>
      </section>

      <!-- 烹饪条件 -->
      <section class="section">
        <div class="sec-head">
          <span class="sec-title">烹饪条件</span>
          <span class="sec-desc">决定菜谱的复杂度和时间安排</span>
        </div>

        <div class="condition-grid">
          <div class="cond-item">
            <label>单餐可接受烹饪时间</label>
            <div class="slider-row">
              <el-slider v-model="form.cooking_time_limit" :min="5" :max="120" :step="5" :show-tooltip="false" />
              <span class="slider-val num">{{ form.cooking_time_limit }} 分钟</span>
            </div>
          </div>

          <div class="cond-item">
            <label>每天吃几餐</label>
            <el-radio-group v-model="form.meal_count" size="default">
              <el-radio-button :value="3">三餐</el-radio-button>
              <el-radio-button :value="4">三餐+加餐</el-radio-button>
              <el-radio-button :value="5">少量多餐</el-radio-button>
            </el-radio-group>
          </div>

          <div class="cond-item">
            <label>烹饪难度</label>
            <el-radio-group v-model="form.difficulty_preference" size="default">
              <el-radio-button value="easy">越简单越好</el-radio-button>
              <el-radio-button value="medium">适中</el-radio-button>
              <el-radio-button value="hard">愿意花时间</el-radio-button>
            </el-radio-group>
          </div>

          <div class="cond-item">
            <label>预算水平</label>
            <el-radio-group v-model="form.budget_level" size="default">
              <el-radio-button value="low">实惠</el-radio-button>
              <el-radio-button value="medium">中等</el-radio-button>
              <el-radio-button value="high">不太计较</el-radio-button>
            </el-radio-group>
          </div>
        </div>
      </section>

      <div class="actions">
        <el-button @click="loadPrefs">重置</el-button>
        <el-button type="primary" :loading="saving" @click="handleSave">保存偏好</el-button>
      </div>
    </div>

    <!-- 右侧：影响预览 -->
    <div class="side-col">
      <div class="card card-pad">
        <div class="card-title"><span>这些设置会带来什么</span></div>
        <ul class="impact-list">
          <li v-if="form.allergies.length">
            <span class="i-dot danger" />
            <span>
              <b>{{ form.allergies.join('、') }}</b> 会被强制排除，
              生成后若仍出现这些成分，整份食谱会被退回重做
            </span>
          </li>
          <li v-else>
            <span class="i-dot muted" />
            <span>还没填过敏原。如果你有食物过敏，务必填上</span>
          </li>

          <li v-if="form.disliked_foods.length">
            <span class="i-dot warn" />
            <span><b>{{ form.disliked_foods.join('、') }}</b> 会尽量避开（候选不足时可能仍出现）</span>
          </li>

          <li>
            <span class="i-dot ok" />
            <span>
              每天 {{ form.meal_count }} 餐，单餐控制在
              <b>{{ form.cooking_time_limit }} 分钟</b>内，
              做法难度偏 <b>{{ difficultyText }}</b>
            </span>
          </li>

          <li v-if="form.preferred_flavors.length">
            <span class="i-dot ok" />
            <span>口味偏 <b>{{ form.preferred_flavors.join('、') }}</b>，同类食材会优先选这些做法</span>
          </li>
        </ul>
      </div>

      <div class="card card-pad tip-card">
        <div class="tip-title">为什么过敏原要单独处理</div>
        <p>
          口味不满意只是"这顿吃得不开胃"，过敏是可能进急诊的事。
          所以系统把两者放在完全不同的优先级：
          口味是打分的加减项，过敏原是一票否决的过滤条件。
        </p>
        <p>
          这也是为什么校验节点会拿生成结果去反查过敏原 ——
          大模型经常会"嘴上答应、实际照旧"，必须独立核对一遍。
        </p>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import api from '@/api'
import { useUserStore } from '@/stores/user'

const store = useUserStore()
const saving = ref(false)

const form = reactive({
  preferred_flavors: [] as string[],
  disliked_foods: [] as string[],
  preferred_cuisines: [] as string[],
  allergies: [] as string[],
  cooking_time_limit: 45,
  difficulty_preference: 'medium',
  budget_level: 'medium',
  meal_count: 3,
})

const flavorOptions = ['清淡', '偏咸', '偏甜', '辛辣', '鲜香', '酸甜', '麻香']
const cuisineOptions = ['家常菜', '粤菜', '川菜', '北方菜', '苏菜', '西餐', '日料']
const allergyOptions = ['花生', '坚果', '牛奶', '鸡蛋', '大豆', '鱼', '虾', '蟹', '贝类', '麸质', '芒果', '香菜']
const dislikeOptions = ['香菜', '苦瓜', '芹菜', '内脏', '肥肉', '葱', '姜', '蒜', '木耳', '茄子', '羊肉']

const difficultyText = computed(() => (
  { easy: '简单', medium: '适中', hard: '愿意花时间' }[form.difficulty_preference] || '适中'
))

async function loadPrefs() {
  if (!store.userId) return
  try {
    const data = await api.getPreferences(store.userId)
    Object.assign(form, {
      preferred_flavors: data.preferred_flavors || [],
      disliked_foods: data.disliked_foods || [],
      preferred_cuisines: data.preferred_cuisines || [],
      allergies: data.allergies || [],
      cooking_time_limit: data.cooking_time_limit || 45,
      difficulty_preference: data.difficulty_preference || 'medium',
      budget_level: data.budget_level || 'medium',
      meal_count: data.meal_count || 3,
    })
  } catch (e: any) {
    ElMessage.error(e.message || '加载偏好失败')
  }
}

async function handleSave() {
  if (!store.userId) return
  saving.value = true
  try {
    await api.savePreferences(store.userId, { ...form })
    ElMessage.success('偏好已保存，下次生成食谱会生效')
  } catch (e: any) {
    ElMessage.error(e.message || '保存失败')
  } finally {
    saving.value = false
  }
}

onMounted(loadPrefs)
</script>

<style scoped>
.pref-page {
  display: grid;
  grid-template-columns: 1.6fr 1fr;
  gap: 16px;
  align-items: start;
}

.section {
  padding: 16px 0;
  border-bottom: 1px dashed var(--line);
}
.section:last-of-type { border-bottom: none; }

.allergy-section {
  background: #fffafa;
  border: 1px solid #f8dede;
  border-radius: var(--radius-sm);
  padding: 15px 16px;
  margin-bottom: 6px;
  border-bottom: 1px solid #f8dede;
}

.sec-head {
  display: flex;
  align-items: baseline;
  gap: 10px;
  margin-bottom: 11px;
  flex-wrap: wrap;
}
.sec-title {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: 13px;
  font-weight: 600;
}
.sec-badge {
  font-size: 10px;
  font-weight: 600;
  color: var(--danger);
  background: var(--danger-bg);
  padding: 1px 7px;
  border-radius: 10px;
}
.sec-desc {
  font-size: 11.5px;
  color: var(--text-3);
}

.chip-group {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.chip-group :deep(.el-checkbox-button__inner) {
  border-radius: 8px !important;
  border: 1px solid var(--line) !important;
  box-shadow: none !important;
  font-size: 12.5px;
  padding: 8px 16px;
  transition: all .15s;
}
.chip-group :deep(.el-checkbox-button__inner:hover) {
  border-color: var(--brand-border) !important;
  color: var(--brand-dark);
}
.chip-group :deep(.el-checkbox-button.is-checked .el-checkbox-button__inner) {
  background: var(--brand-light) !important;
  border-color: var(--brand) !important;
  color: var(--brand-dark) !important;
  font-weight: 600;
}

.condition-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 18px 24px;
}
.cond-item label {
  display: block;
  font-size: 12.5px;
  color: var(--text-2);
  margin-bottom: 9px;
}
.slider-row {
  display: flex;
  align-items: center;
  gap: 14px;
}
.slider-row :deep(.el-slider) { flex: 1; }
.slider-val {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--brand-dark);
  min-width: 58px;
  text-align: right;
}

.actions {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  padding-top: 18px;
  margin-top: 4px;
  border-top: 1px solid var(--line);
}

/* 右侧 */
.side-col {
  display: flex;
  flex-direction: column;
  gap: 16px;
  position: sticky;
  top: 0;
}

.impact-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 13px;
}
.impact-list li {
  display: flex;
  gap: 10px;
  font-size: 12.5px;
  line-height: 1.65;
  color: var(--text-2);
}
.impact-list b { color: var(--text-1); }
.i-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  margin-top: 7px;
  flex-shrink: 0;
}
.i-dot.danger { background: var(--danger); }
.i-dot.warn { background: var(--warn); }
.i-dot.ok { background: var(--brand); }
.i-dot.muted { background: #ccd6d1; }

.tip-card { background: #fbfdfc; }
.tip-title {
  font-size: 13px;
  font-weight: 600;
  margin-bottom: 9px;
  color: var(--text-1);
}
.tip-card p {
  margin: 0 0 9px;
  font-size: 12px;
  line-height: 1.75;
  color: var(--text-2);
}
.tip-card p:last-child { margin-bottom: 0; }

:deep(.el-select__wrapper) { border-radius: 8px; }

@media (max-width: 1200px) {
  .pref-page { grid-template-columns: 1fr; }
  .side-col { position: static; }
  .condition-grid { grid-template-columns: 1fr; }
}
</style>
