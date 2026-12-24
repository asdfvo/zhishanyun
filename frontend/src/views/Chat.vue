<template>
  <div class="chat-page">
    <!-- ============ 对话区 ============ -->
    <div class="card chat-card">
      <div class="chat-head">
        <div class="ch-left">
          <div class="ch-avatar">🥗</div>
          <div>
            <div class="ch-name">智膳云</div>
            <div class="ch-status">
              <span class="status-dot" />
              {{ llmEnabled ? '大模型在线 · 回答基于营养知识库' : '离线规则模式 · 回答基于内置知识库' }}
            </div>
          </div>
        </div>
        <el-tooltip content="清空当前对话" placement="bottom">
          <el-button text :disabled="messages.length === 0" @click="handleClear">
            <el-icon><Delete /></el-icon>
          </el-button>
        </el-tooltip>
      </div>

      <div ref="scrollRef" class="chat-body">
        <!-- 空态：给三个能直接点的建议问题，比"请输入问题"友好 -->
        <div v-if="messages.length === 0" class="chat-empty">
          <div class="ce-icon">💬</div>
          <h3>有什么想问的？</h3>
          <p>我会结合你的体检数据和营养学知识库回答，答案下面会标出依据来源。</p>
          <div class="ce-chips">
            <div v-for="q in quickQuestions.slice(0, 4)" :key="q" class="ce-chip" @click="send(q)">
              {{ q }}
            </div>
          </div>
        </div>

        <!-- 消息列表 -->
        <div
          v-for="(m, i) in messages"
          :key="i"
          class="msg-row"
          :class="m.role"
        >
          <div v-if="m.role === 'assistant'" class="msg-avatar">🥗</div>
          <div class="msg-main">
            <div class="bubble" :class="m.role">
              <div v-if="m.role === 'assistant'" class="md" v-html="render(m.content)" />
              <div v-else class="plain">{{ m.content }}</div>
            </div>
            <div v-if="m.citations?.length" class="msg-cites">
              <span class="mc-label">依据</span>
              <el-tag
                v-for="(c, ci) in m.citations.slice(0, 3)"
                :key="ci"
                size="small"
                effect="plain"
                type="info"
              >
                {{ c.title }}
              </el-tag>
            </div>
          </div>
        </div>

        <!-- 思考中 -->
        <div v-if="thinking" class="msg-row assistant">
          <div class="msg-avatar">🥗</div>
          <div class="bubble assistant thinking">
            <span class="tdot" /><span class="tdot" /><span class="tdot" />
          </div>
        </div>
      </div>

      <div class="chat-input">
        <el-input
          v-model="input"
          type="textarea"
          :rows="2"
          resize="none"
          placeholder="描述你的疑问，例如：血压偏高，早餐吃什么比较合适？"
          :disabled="thinking"
          @keydown.enter.exact.prevent="send()"
        />
        <div class="ci-foot">
          <span class="ci-hint">Enter 发送 · Shift + Enter 换行</span>
          <el-button
            type="primary"
            :loading="thinking"
            :disabled="!input.trim()"
            @click="send()"
          >
            发送
          </el-button>
        </div>
      </div>
    </div>

    <!-- ============ 右侧 ============ -->
    <div class="side-col">
      <div class="card card-pad">
        <div class="card-title"><span>常见问题</span></div>
        <div class="q-list">
          <div v-for="q in quickQuestions" :key="q" class="q-item" @click="send(q)">
            <span>{{ q }}</span>
            <el-icon :size="12"><ArrowRight /></el-icon>
          </div>
        </div>
      </div>

      <div class="card card-pad">
        <div class="card-title">
          <span>我的健康基线</span>
          <span class="sub">回答时会参考</span>
        </div>
        <div v-if="!store.analysis" class="side-empty">
          还没有体检数据，建议先录入，回答会更贴合你的情况。
          <a @click="$router.push('/health')">去录入 →</a>
        </div>
        <div v-else class="baseline">
          <div class="bl-row">
            <span class="bl-label">BMI</span>
            <span class="bl-val num">{{ store.analysis.bmi ?? '—' }} · {{ store.analysis.bmi_level }}</span>
          </div>
          <div class="bl-row">
            <span class="bl-label">风险等级</span>
            <span class="risk-badge" :class="'risk-' + store.analysis.risk_level">
              {{ { high: '偏高', medium: '中等', low: '较低' }[store.analysis.risk_level] }}
            </span>
          </div>
          <div class="bl-row">
            <span class="bl-label">每日目标</span>
            <span class="bl-val num">{{ store.analysis.target_calories }} kcal</span>
          </div>
          <div class="bl-row">
            <span class="bl-label">钠上限</span>
            <span class="bl-val num">{{ store.analysis.nutrition_targets?.sodium_mg }} mg</span>
          </div>
          <div v-if="conditions.length" class="bl-tags">
            <el-tag
              v-for="c in conditions"
              :key="c"
              size="small"
              type="warning"
              effect="plain"
            >
              {{ conditionText(c) }}
            </el-tag>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Delete, ArrowRight } from '@element-plus/icons-vue'
import { marked } from 'marked'
import api from '@/api'
import { useUserStore } from '@/stores/user'

const store = useUserStore()

const messages = ref<{ role: string; content: string; citations?: any[] }[]>([])
const input = ref('')
const thinking = ref(false)
const scrollRef = ref<HTMLElement>()

const SESSION = 'default'

const llmEnabled = computed(() => store.systemInfo?.llm?.enabled ?? false)

const quickQuestions = [
  '我血压偏高，平时做菜该怎么控盐？',
  '空腹血糖 6.8 算严重吗？要怎么吃？',
  '尿酸高是不是不能吃豆制品？',
  '减肥总是卡在平台期怎么办？',
  '外卖党怎么点餐才健康？',
  '血脂高需要完全不吃油吗？',
]

// 从体检分析里推出用户有哪些问题（和 risk_flags 的 key 对应）
const conditions = computed(() => {
  const flags = store.analysis?.risk_flags || []
  const set = new Set<string>()
  for (const f of flags) {
    if (f.level === 'normal') continue
    if (f.key === 'fasting_glucose' || f.key === 'postprandial_glucose') set.add('diabetes')
    if (f.key === 'blood_pressure') set.add('hypertension')
    if (['total_cholesterol', 'triglycerides', 'ldl_cholesterol', 'hdl_cholesterol'].includes(f.key)) set.add('hyperlipidemia')
    if (f.key === 'uric_acid') set.add('hyperuricemia')
    if (f.key === 'liver') set.add('fatty_liver')
    if (f.key === 'bmi' && (store.analysis?.bmi || 0) >= 24) set.add('obesity')
  }
  return Array.from(set)
})

function conditionText(c: string) {
  return {
    diabetes: '血糖偏高',
    hypertension: '血压偏高',
    hyperlipidemia: '血脂偏高',
    hyperuricemia: '尿酸偏高',
    fatty_liver: '肝功偏高',
    obesity: '体重超标',
    anemia: '贫血',
  }[c] || c
}

/**
 * 渲染 markdown。
 *
 * 这里用 v-html 是有 XSS 风险的：如果模型返回 `<img onerror=...>` 这类内容，
 * 浏览器会执行它。
 * 本项目的风险面很小（内容是营养师回答 + 我们自己的知识库，不接用户 HTML），
 * 但真实产品必须加 DOMPurify 之类的清洗。
 * 这里做一层最小兜底：把 script 标签和常见事件属性干掉。
 */
function render(text: string): string {
  const html = marked.parse(text || '', { async: false }) as string
  return html
    .replace(/<script[\s\S]*?<\/script>/gi, '')
    .replace(/ on\w+\s*=\s*"[^"]*"/gi, '')
    .replace(/ on\w+\s*=\s*'[^']*'/gi, '')
}

async function scrollToBottom() {
  await nextTick()
  const el = scrollRef.value
  if (el) el.scrollTop = el.scrollHeight
}

async function send(text?: string) {
  const content = (text ?? input.value).trim()
  if (!content || thinking.value) return

  input.value = ''
  messages.value.push({ role: 'user', content })
  thinking.value = true
  await scrollToBottom()

  try {
    const data = await api.chat(store.userId, content, SESSION)
    messages.value.push({
      role: 'assistant',
      content: data.answer,
      citations: data.citations,
    })
  } catch (e: any) {
    messages.value.push({
      role: 'assistant',
      content: `抱歉，回答失败了：${e.message || '请稍后重试'}`,
    })
  } finally {
    thinking.value = false
    await scrollToBottom()
  }
}

async function handleClear() {
  try {
    await ElMessageBox.confirm('清空当前对话记录？', '确认', {
      confirmButtonText: '清空', cancelButtonText: '取消', type: 'warning',
    })
  } catch {
    return
  }
  try {
    await api.clearHistory(store.userId, SESSION)
    messages.value = []
    ElMessage.success('已清空')
  } catch (e: any) {
    ElMessage.error(e.message || '清空失败')
  }
}

async function loadHistory() {
  try {
    const rows = await api.getHistory(store.userId, SESSION)
    messages.value = rows.map((r: any) => ({
      role: r.role,
      content: r.content,
      citations: r.citations || [],
    }))
    await scrollToBottom()
  } catch {
    messages.value = []
  }
}

onMounted(async () => {
  if (!store.analysis) await store.fetchAnalysis()
  await loadHistory()
})
</script>

<style scoped>
.chat-page {
  display: grid;
  grid-template-columns: 1.75fr 1fr;
  gap: 16px;
  height: calc(100vh - 132px);
  align-items: stretch;
}

/* ---------------- 对话卡 ---------------- */
.chat-card {
  display: flex;
  flex-direction: column;
  overflow: hidden;
  min-height: 0;
}

.chat-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 15px 20px;
  border-bottom: 1px solid var(--line);
  flex-shrink: 0;
}
.ch-left { display: flex; align-items: center; gap: 11px; }
.ch-avatar {
  width: 36px;
  height: 36px;
  border-radius: 10px;
  background: var(--brand-light);
  display: grid;
  place-items: center;
  font-size: 18px;
}
.ch-name { font-size: 13.5px; font-weight: 700; }
.ch-status {
  display: flex;
  align-items: center;
  gap: 5px;
  font-size: 11px;
  color: var(--text-3);
  margin-top: 1px;
}
.status-dot {
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: var(--brand);
  animation: soft-pulse 2.2s ease-in-out infinite;
}

.chat-body {
  flex: 1;
  overflow-y: auto;
  padding: 20px;
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-height: 0;
  background: linear-gradient(180deg, #fbfdfc 0%, #ffffff 180px);
}

/* 空态 */
.chat-empty {
  margin: auto;
  text-align: center;
  max-width: 400px;
  padding: 30px 0;
}
.ce-icon { font-size: 38px; margin-bottom: 12px; }
.chat-empty h3 { margin: 0 0 7px; font-size: 16px; }
.chat-empty p {
  margin: 0 0 20px;
  font-size: 12.5px;
  color: var(--text-3);
  line-height: 1.75;
}
.ce-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  justify-content: center;
}
.ce-chip {
  padding: 8px 14px;
  border-radius: 20px;
  border: 1px solid var(--line);
  background: #fff;
  font-size: 12px;
  color: var(--text-2);
  cursor: pointer;
  transition: all .15s;
}
.ce-chip:hover {
  border-color: var(--brand);
  color: var(--brand-dark);
  background: var(--brand-light);
}

/* 消息 */
.msg-row {
  display: flex;
  gap: 10px;
  max-width: 100%;
}
.msg-row.user { justify-content: flex-end; }

.msg-avatar {
  width: 29px;
  height: 29px;
  border-radius: 9px;
  background: var(--brand-light);
  display: grid;
  place-items: center;
  font-size: 14px;
  flex-shrink: 0;
  margin-top: 2px;
}

.msg-main {
  max-width: 78%;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 7px;
}
.msg-row.user .msg-main { align-items: flex-end; }

.bubble {
  padding: 11px 15px;
  border-radius: 14px;
  font-size: 13.5px;
  line-height: 1.78;
  word-break: break-word;
}
.bubble.assistant {
  background: #fff;
  border: 1px solid var(--line);
  border-top-left-radius: 4px;
  color: var(--text-1);
}
.bubble.user {
  background: var(--brand);
  color: #fff;
  border-top-right-radius: 4px;
}
.plain { white-space: pre-wrap; }

/* markdown 渲染后的样式（v-html 内容不能用 scoped 直接选中，要用 :deep） */
.md :deep(p) { margin: 0 0 9px; }
.md :deep(p:last-child) { margin-bottom: 0; }
.md :deep(strong) { font-weight: 700; color: var(--text-1); }
.md :deep(ul), .md :deep(ol) { margin: 0 0 9px; padding-left: 20px; }
.md :deep(li) { margin-bottom: 4px; }
.md :deep(h1), .md :deep(h2), .md :deep(h3) {
  font-size: 14px;
  margin: 12px 0 7px;
  font-weight: 700;
}
.md :deep(code) {
  background: #f2f5f4;
  padding: 1px 5px;
  border-radius: 4px;
  font-size: 12px;
}
.md :deep(blockquote) {
  margin: 8px 0;
  padding: 6px 12px;
  border-left: 3px solid var(--brand-border);
  background: #f9fcfb;
  color: var(--text-2);
}

.msg-cites {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  padding-left: 2px;
}
.mc-label {
  font-size: 10.5px;
  color: var(--text-3);
}

/* 思考中三点动画 */
.thinking {
  display: flex;
  gap: 4px;
  padding: 14px 16px;
}
.tdot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--text-3);
  animation: bounce 1.3s ease-in-out infinite;
}
.tdot:nth-child(2) { animation-delay: .16s; }
.tdot:nth-child(3) { animation-delay: .32s; }
@keyframes bounce {
  0%, 60%, 100% { transform: translateY(0); opacity: .4; }
  30% { transform: translateY(-5px); opacity: 1; }
}

/* 输入区 */
.chat-input {
  padding: 14px 18px 16px;
  border-top: 1px solid var(--line);
  flex-shrink: 0;
  background: #fff;
}
.chat-input :deep(.el-textarea__inner) {
  border-radius: 10px;
  padding: 10px 13px;
  font-size: 13.5px;
  line-height: 1.65;
  box-shadow: none;
  border: 1px solid var(--line);
  transition: border-color .16s;
}
.chat-input :deep(.el-textarea__inner:focus) {
  border-color: var(--brand);
}
.ci-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-top: 10px;
}
.ci-hint { font-size: 11px; color: var(--text-3); }

/* ---------------- 右侧 ---------------- */
.side-col {
  display: flex;
  flex-direction: column;
  gap: 16px;
  overflow-y: auto;
}

.q-list { display: flex; flex-direction: column; }
.q-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 10px 9px;
  border-radius: var(--radius-sm);
  font-size: 12.5px;
  color: var(--text-2);
  cursor: pointer;
  transition: background .14s, color .14s;
  line-height: 1.5;
}
.q-item:hover {
  background: var(--brand-light);
  color: var(--brand-dark);
}
.q-item .el-icon { color: var(--text-3); flex-shrink: 0; }

.side-empty {
  font-size: 12.5px;
  color: var(--text-3);
  line-height: 1.8;
}
.side-empty a {
  color: var(--brand);
  font-weight: 600;
  cursor: pointer;
  margin-left: 3px;
}

.baseline { display: flex; flex-direction: column; gap: 10px; }
.bl-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 12.5px;
}
.bl-label { color: var(--text-3); }
.bl-val { font-weight: 600; color: var(--text-1); }
.bl-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  padding-top: 10px;
  border-top: 1px dashed var(--line);
}

@media (max-width: 1280px) {
  .chat-page {
    grid-template-columns: 1fr;
    height: auto;
  }
  .chat-card { height: calc(100vh - 200px); }
  .side-col { overflow: visible; }
}
</style>
