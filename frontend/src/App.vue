<template>
  <!--
    登录页这类公开页面要全屏，不能带侧边栏。
    如果所有页面都走同一套 layout，登录页会被侧边栏挤掉 232px，
    左右分栏的视觉重心全歪掉。
    所以这里按路由的 meta.public 分流：公开页直接渲染，
    业务页才套 layout。
  -->
  <router-view v-if="isPublicPage" />

  <div v-else class="layout">
    <!-- ============ 侧边栏 ============ -->
    <aside class="sidebar">
      <div class="brand">
        <div class="brand-mark">🥗</div>
        <div class="brand-text">
          <div class="brand-name">智膳云</div>
          <div class="brand-sub">智能饮食规划</div>
        </div>
      </div>

      <nav class="nav">
        <router-link
          v-for="item in navItems"
          :key="item.path"
          :to="item.path"
          class="nav-item"
          :class="{ active: isActive(item.path) }"
        >
          <el-icon :size="17"><component :is="item.icon" /></el-icon>
          <span>{{ item.label }}</span>
          <!-- 当前页用左侧竖条标记，比整块高亮更克制 -->
          <i v-if="isActive(item.path)" class="nav-bar" />
        </router-link>
      </nav>

      <div class="sidebar-foot">
        <!-- 把"当前用什么在思考"暴露给用户。没配大模型时说清楚，
             免得用户以为 AI 效果就这么差，其实是离线规则模式 -->
        <div class="engine-card" :class="{ offline: !llmEnabled }">
          <div class="engine-dot" />
          <div class="engine-info">
            <div class="engine-title">{{ llmEnabled ? '大模型已接入' : '规则引擎模式' }}</div>
            <div class="engine-sub">{{ llmEnabled ? store.systemInfo?.llm?.model : '未配置 API Key' }}</div>
          </div>
          <!-- 左下角设置按钮：打开模型设置弹窗，快速配置 API Key / 模型 -->
          <el-tooltip content="模型设置" placement="top">
            <button class="engine-gear" type="button" aria-label="模型设置" @click="openSettings">
              <el-icon :size="15"><Setting /></el-icon>
            </button>
          </el-tooltip>
        </div>

        <div class="user-row">
          <div class="avatar">{{ store.user?.username?.slice(0, 1)?.toUpperCase() || 'U' }}</div>
          <div class="user-meta">
            <div class="user-name">{{ store.user?.username || '未登录' }}</div>
            <div class="user-sub">
              {{ store.user?.gender === 'female' ? '女' : store.user?.gender === 'male' ? '男' : '—' }}
              · {{ store.user?.age || '—' }}岁
            </div>
          </div>
          <el-tooltip content="退出登录" placement="top">
            <el-icon class="logout" @click="handleLogout"><SwitchButton /></el-icon>
          </el-tooltip>
        </div>
      </div>
    </aside>

    <!-- ============ 主区域 ============ -->
    <main class="main">
      <header class="topbar">
        <div>
          <h1 class="page-title">{{ currentTitle }}</h1>
          <p class="page-desc">{{ currentDesc }}</p>
        </div>
        <div class="topbar-right">
          <div v-if="store.analysis" class="risk-pill" :class="'risk-' + store.analysis.risk_level">
            <span class="dot" />
            健康风险：{{ riskText }}
          </div>
        </div>
      </header>

      <div class="content">
        <router-view v-slot="{ Component }">
          <transition name="page" mode="out-in">
            <component :is="Component" />
          </transition>
        </router-view>
      </div>
    </main>

    <!-- ============ 模型设置弹窗 ============ -->
    <el-dialog
      v-model="settingsVisible"
      width="560px"
      class="settings-dialog"
      :close-on-click-modal="false"
      @closed="onSettingsClosed"
    >
      <template #header>
        <div class="sd-head">
          <div class="sd-head-icon"><el-icon :size="18"><Key /></el-icon></div>
          <div>
            <div class="sd-title">模型设置</div>
            <div class="sd-sub">配置大模型 API Key 与模型，保存后立即生效，无需重启</div>
          </div>
        </div>
      </template>

      <div v-loading="settingsLoading" class="sd-body">
        <div class="sd-status" :class="{ on: llmEnabled }">
          <span class="sd-status-dot" />
          <span v-if="llmEnabled">当前：大模型已接入 · {{ remoteSettings?.llm?.model || store.systemInfo?.llm?.model }}</span>
          <span v-else>当前：规则引擎模式（未配置 API Key）</span>
        </div>

        <div class="sd-field">
          <label class="sd-label">服务商预设</label>
          <el-select v-model="settingsForm.provider" style="width: 100%" @change="onProviderChange">
            <el-option v-for="p in PROVIDER_PRESETS" :key="p.key" :label="p.label" :value="p.key" />
          </el-select>
        </div>

        <div class="sd-field">
          <label class="sd-label">API Key</label>
          <div class="sd-key-row">
            <el-input
              v-model="settingsForm.api_key"
              type="password"
              show-password
              autocomplete="new-password"
              spellcheck="false"
              :placeholder="hasKey ? `已保存 ${keyMasked}（留空表示不修改）` : '请输入 API Key，如 sk-...'"
            />
            <el-button v-if="hasKey" plain type="danger" :loading="savingSettings" @click="clearSavedKey">
              清除
            </el-button>
          </div>
          <div class="sd-hint">留空保存 = 保持原密钥不变；输入新值保存 = 覆盖原密钥</div>
        </div>

        <div class="sd-field">
          <label class="sd-label">Base URL</label>
          <el-input
            v-model="settingsForm.base_url"
            placeholder="https://dashscope.aliyuncs.com/compatible-mode/v1"
            spellcheck="false"
          />
        </div>

        <div class="sd-grid">
          <div class="sd-field">
            <label class="sd-label">对话 / 生成模型</label>
            <el-input v-model="settingsForm.model" placeholder="qwen-plus" spellcheck="false" />
          </div>
          <div class="sd-field">
            <label class="sd-label">视觉模型（图片报告识别）</label>
            <el-input v-model="settingsForm.vision_model" placeholder="qwen-vl-plus" spellcheck="false" />
          </div>
        </div>

        <div class="sd-privacy">
          <el-icon class="sd-privacy-icon"><Lock /></el-icon>
          <div>
            <div class="sd-privacy-title">密钥隐私保护</div>
            <ul>
              <li>API Key 只写入服务端 <code>backend/.env</code>，接口只返回掩码（{{ hasKey ? keyMasked : '未配置' }}），绝不回传明文</li>
              <li>浏览器不存储、不缓存明文密钥，保存后输入框立即清空；<code>.env</code> 已在 <code>.gitignore</code> 中，不会随代码上传</li>
              <li>上传的体检报告文件只在服务端内存中识别，不保存原文件</li>
            </ul>
          </div>
        </div>

        <div v-if="testResult" class="sd-test" :class="testResult.ok ? 'ok' : 'err'">
          <el-icon><CircleCheck v-if="testResult.ok" /><Warning v-else /></el-icon>
          <span>{{ testResult.message }}</span>
        </div>
      </div>

      <template #footer>
        <div class="sd-foot">
          <el-tooltip content="使用已保存的配置发一条最小请求，验证 Key / 地址 / 模型是否可用" placement="top">
            <el-button :loading="testing" :disabled="!hasKey" @click="testConnection">测试连接</el-button>
          </el-tooltip>
          <div class="sd-foot-right">
            <el-button @click="settingsVisible = false">取消</el-button>
            <el-button type="primary" :loading="savingSettings" @click="saveSettings">保存并应用</el-button>
          </div>
        </div>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import {
  DataAnalysis, FirstAidKit, Setting, Bowl, ChatDotRound, SwitchButton,
  Key, Lock, CircleCheck, Warning,
} from '@element-plus/icons-vue'
import api from '@/api'
import { useUserStore } from '@/stores/user'

const store = useUserStore()
const route = useRoute()
const router = useRouter()

const navItems = [
  { path: '/dashboard', label: '健康总览', icon: DataAnalysis, desc: '体检指标解读与饮食目标' },
  { path: '/health', label: '体检报告', icon: FirstAidKit, desc: '录入与查看历史体检数据' },
  { path: '/preferences', label: '口味偏好', icon: Setting, desc: '口味、忌口、过敏原与烹饪条件' },
  { path: '/meal-plan', label: '智能食谱', icon: Bowl, desc: '七角色多 Agent 协作生成周食谱' },
  { path: '/chat', label: 'AI 咨询', icon: ChatDotRound, desc: '与营养师对话，答案有据可查' },
]

// 公开页面（登录/注册）不套主框架
const isPublicPage = computed(() => route.meta.public === true)

const llmEnabled = computed(() => store.systemInfo?.llm?.enabled ?? false)

const riskText = computed(() => {
  const m: Record<string, string> = { high: '偏高', medium: '中等', low: '较低' }
  return m[store.analysis?.risk_level || 'low'] || '未知'
})

// 用 startsWith 而不是全等，这样 /meal-plan/3 详情页也能高亮"智能食谱"
function isActive(path: string) {
  return route.path === path || route.path.startsWith(path + '/')
}

const currentTitle = computed(() => {
  const item = navItems.find(i => isActive(i.path))
  if (item) return item.label
  if (route.path.startsWith('/meal-plan/')) return '食谱详情'
  return '智膳云'
})

const currentDesc = computed(() => {
  const item = navItems.find(i => isActive(i.path))
  return item ? item.desc : ''
})

function handleLogout() {
  store.logout()
  router.push('/login')
}

// ============================================================
// 模型设置弹窗
// ============================================================

// 常见服务商预设：选一下自动填好 Base URL / 模型，不用自己查文档
const PROVIDER_PRESETS = [
  {
    key: 'dashscope',
    label: '通义千问（阿里云百炼）',
    base_url: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
    model: 'qwen-plus',
    vision_model: 'qwen-vl-plus',
  },
  {
    key: 'deepseek',
    label: 'DeepSeek',
    base_url: 'https://api.deepseek.com/v1',
    model: 'deepseek-chat',
    vision_model: '',
  },
  {
    key: 'zhipu',
    label: '智谱 GLM',
    base_url: 'https://open.bigmodel.cn/api/paas/v4',
    model: 'glm-4-flash',
    vision_model: 'glm-4v-flash',
  },
  {
    key: 'siliconflow',
    label: '硅基流动',
    base_url: 'https://api.siliconflow.cn/v1',
    model: 'Qwen/Qwen2.5-7B-Instruct',
    vision_model: '',
  },
  {
    key: 'openai',
    label: 'OpenAI',
    base_url: 'https://api.openai.com/v1',
    model: 'gpt-4o-mini',
    vision_model: 'gpt-4o-mini',
  },
  { key: 'custom', label: '自定义 / 其他兼容接口', base_url: '', model: '', vision_model: '' },
]

const settingsVisible = ref(false)
const settingsLoading = ref(false)
const savingSettings = ref(false)
const testing = ref(false)
const testResult = ref<{ ok: boolean; message: string } | null>(null)
// 服务端返回的设置视图（只有掩码，没有明文 Key）
const remoteSettings = ref<any>(null)

// 表单里的 api_key 只存在于内存，保存成功后立即清空，不写 localStorage
const settingsForm = reactive({
  provider: 'custom',
  base_url: '',
  model: '',
  vision_model: '',
  api_key: '',
})

const hasKey = computed(() => !!remoteSettings.value?.llm?.has_key)
const keyMasked = computed(() => remoteSettings.value?.llm?.key_masked || '')

// 根据已保存的 Base URL 反推服务商预设，识别不出来就落到"自定义"
function detectProvider(url: string): string {
  const u = (url || '').toLowerCase()
  if (!u) return 'custom'
  const hit = PROVIDER_PRESETS.find(
    p => p.key !== 'custom' && u.startsWith(p.base_url.toLowerCase().replace(/\/v1$/, '')),
  )
  return hit ? hit.key : 'custom'
}

async function loadSettings() {
  settingsLoading.value = true
  try {
    const data = await api.getSettings()
    remoteSettings.value = data
    settingsForm.base_url = data.llm?.base_url || ''
    settingsForm.model = data.llm?.model || ''
    settingsForm.vision_model = data.llm?.vision_model || ''
    settingsForm.provider = detectProvider(settingsForm.base_url)
  } catch (e: any) {
    ElMessage.error(e.message || '读取模型设置失败')
  } finally {
    settingsLoading.value = false
  }
}

async function openSettings() {
  settingsVisible.value = true
  testResult.value = null
  settingsForm.api_key = ''
  await loadSettings()
}

function onProviderChange(key: string) {
  const preset = PROVIDER_PRESETS.find(p => p.key === key)
  if (!preset || key === 'custom') return
  settingsForm.base_url = preset.base_url
  settingsForm.model = preset.model
  settingsForm.vision_model = preset.vision_model
  testResult.value = null
}

async function saveSettings() {
  if (!settingsForm.base_url.trim()) {
    ElMessage.warning('请填写 Base URL')
    return
  }
  if (!settingsForm.model.trim()) {
    ElMessage.warning('请填写对话模型名称')
    return
  }
  savingSettings.value = true
  try {
    const payload: any = {
      base_url: settingsForm.base_url.trim(),
      model: settingsForm.model.trim(),
      vision_model: settingsForm.vision_model.trim(),
    }
    // 只有用户真的输入了新 Key 才提交；留空表示不改服务端已有密钥
    if (settingsForm.api_key.trim()) payload.api_key = settingsForm.api_key.trim()

    const data = await api.updateSettings(payload)
    remoteSettings.value = data
    // 保存成功后立刻清空输入框，明文不残留在页面上
    settingsForm.api_key = ''
    testResult.value = null
    await store.fetchSystemInfo()
    ElMessage.success('设置已保存并立即生效')
  } catch (e: any) {
    ElMessage.error(e.message || '保存失败')
  } finally {
    savingSettings.value = false
  }
}

async function clearSavedKey() {
  savingSettings.value = true
  try {
    const data = await api.updateSettings({ clear_key: true })
    remoteSettings.value = data
    settingsForm.api_key = ''
    testResult.value = null
    await store.fetchSystemInfo()
    ElMessage.success('已清除 API Key，切换为规则引擎模式')
  } catch (e: any) {
    ElMessage.error(e.message || '清除失败')
  } finally {
    savingSettings.value = false
  }
}

async function testConnection() {
  testing.value = true
  testResult.value = null
  try {
    const r = await api.testLlm()
    testResult.value = { ok: !!r.ok, message: r.message || (r.ok ? '连接成功' : '连接失败') }
  } catch (e: any) {
    testResult.value = { ok: false, message: e.message || '测试失败' }
  } finally {
    testing.value = false
  }
}

function onSettingsClosed() {
  // 关闭弹窗时也清空输入，避免下次打开残留
  settingsForm.api_key = ''
  testResult.value = null
}

onMounted(async () => {
  await store.fetchSystemInfo()
})
</script>

<style scoped>
.layout {
  display: flex;
  height: 100vh;
  overflow: hidden;
}

/* ---------------- 侧边栏 ---------------- */
.sidebar {
  width: 232px;
  flex-shrink: 0;
  background: #fff;
  border-right: 1px solid var(--line);
  display: flex;
  flex-direction: column;
  padding: 20px 14px 14px;
}

.brand {
  display: flex;
  align-items: center;
  gap: 11px;
  padding: 0 8px 22px;
}
.brand-mark {
  width: 38px;
  height: 38px;
  border-radius: 11px;
  background: linear-gradient(135deg, #3fb37f, #237a54);
  display: grid;
  place-items: center;
  font-size: 20px;
  box-shadow: 0 4px 12px -4px rgba(47, 158, 110, .5);
}
.brand-name {
  font-size: 15px;
  font-weight: 700;
  letter-spacing: -.2px;
}
.brand-sub {
  font-size: 11px;
  color: var(--text-3);
  margin-top: 1px;
}

.nav {
  display: flex;
  flex-direction: column;
  gap: 2px;
  flex: 1;
}
.nav-item {
  position: relative;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 12px;
  border-radius: 9px;
  color: var(--text-2);
  text-decoration: none;
  font-size: 13.5px;
  transition: background .16s, color .16s;
}
.nav-item:hover {
  background: #f2f7f5;
  color: var(--text-1);
}
.nav-item.active {
  background: var(--brand-light);
  color: var(--brand-dark);
  font-weight: 600;
}
.nav-bar {
  position: absolute;
  left: -14px;
  top: 50%;
  transform: translateY(-50%);
  width: 3px;
  height: 18px;
  border-radius: 0 3px 3px 0;
  background: var(--brand);
}

.sidebar-foot {
  border-top: 1px solid var(--line);
  padding-top: 12px;
}

.engine-card {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 9px 8px 9px 11px;
  border-radius: 9px;
  background: var(--brand-light);
  margin-bottom: 10px;
}
.engine-card.offline {
  background: #f4f6f5;
}
.engine-info {
  flex: 1;
  min-width: 0;
}
/* 左下角设置按钮：克制的小齿轮，hover 才明显 */
.engine-gear {
  flex-shrink: 0;
  width: 26px;
  height: 26px;
  border: none;
  border-radius: 7px;
  background: transparent;
  color: var(--text-3);
  display: grid;
  place-items: center;
  cursor: pointer;
  transition: background .15s, color .15s, transform .15s;
}
.engine-gear:hover {
  background: rgba(35, 122, 84, .12);
  color: var(--brand-dark);
  transform: rotate(30deg);
}
.engine-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--brand);
  flex-shrink: 0;
  animation: soft-pulse 2.4s ease-in-out infinite;
}
.engine-card.offline .engine-dot {
  background: var(--text-3);
  animation: none;
}
.engine-title {
  font-size: 11.5px;
  font-weight: 600;
  color: var(--text-1);
}
.engine-sub {
  font-size: 10.5px;
  color: var(--text-3);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  max-width: 145px;
}

.user-row {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 6px 4px;
}
.avatar {
  width: 32px;
  height: 32px;
  border-radius: 9px;
  background: #eef4f1;
  color: var(--brand-dark);
  display: grid;
  place-items: center;
  font-weight: 700;
  font-size: 13px;
  flex-shrink: 0;
}
.user-meta { flex: 1; min-width: 0; }
.user-name {
  font-size: 13px;
  font-weight: 600;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.user-sub { font-size: 11px; color: var(--text-3); }
.logout {
  cursor: pointer;
  color: var(--text-3);
  transition: color .15s;
}
.logout:hover { color: var(--danger); }

/* ---------------- 主区 ---------------- */
.main {
  flex: 1;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  min-width: 0;
}

.topbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 22px 32px 16px;
  flex-shrink: 0;
}
.page-title {
  margin: 0;
  font-size: 21px;
  font-weight: 700;
  letter-spacing: -.4px;
}
.page-desc {
  margin: 3px 0 0;
  font-size: 12.5px;
  color: var(--text-3);
}

.risk-pill {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 7px 14px;
  border-radius: 20px;
  font-size: 12.5px;
  font-weight: 600;
}
.risk-pill .dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
}
.risk-pill.risk-high { color: var(--danger); background: var(--danger-bg); }
.risk-pill.risk-medium { color: var(--warn); background: var(--warn-bg); }
.risk-pill.risk-low { color: var(--brand); background: var(--brand-light); }

.content {
  flex: 1;
  overflow-y: auto;
  padding: 4px 32px 32px;
}

/* 页面切换过渡 */
.page-enter-active, .page-leave-active {
  transition: opacity .18s ease, transform .18s ease;
}
.page-enter-from { opacity: 0; transform: translateY(6px); }
.page-leave-to { opacity: 0; }

/* ---------------- 模型设置弹窗 ---------------- */
.sd-head {
  display: flex;
  align-items: center;
  gap: 12px;
}
.sd-head-icon {
  width: 38px;
  height: 38px;
  border-radius: 11px;
  background: linear-gradient(135deg, #3fb37f, #237a54);
  color: #fff;
  display: grid;
  place-items: center;
  flex-shrink: 0;
}
.sd-title {
  font-size: 16px;
  font-weight: 700;
  color: var(--text-1);
  line-height: 1.3;
}
.sd-sub {
  font-size: 12px;
  color: var(--text-3);
  margin-top: 2px;
}

.sd-body {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.sd-status {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 9px 12px;
  border-radius: 9px;
  background: #f4f6f5;
  font-size: 12.5px;
  color: var(--text-2);
}
.sd-status.on {
  background: var(--brand-light);
  color: var(--brand-dark);
  font-weight: 600;
}
.sd-status-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--text-3);
  flex-shrink: 0;
}
.sd-status.on .sd-status-dot {
  background: var(--brand);
  animation: soft-pulse 2.4s ease-in-out infinite;
}

.sd-field { display: flex; flex-direction: column; gap: 6px; }
.sd-label {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--text-2);
}
.sd-hint {
  font-size: 11px;
  color: var(--text-3);
  line-height: 1.5;
}
.sd-key-row {
  display: flex;
  gap: 8px;
}
.sd-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}

.sd-privacy {
  display: flex;
  gap: 10px;
  padding: 12px 14px;
  border-radius: 10px;
  background: #f5faf7;
  border: 1px solid #dcefe5;
}
.sd-privacy-icon {
  color: var(--brand-dark);
  font-size: 16px;
  margin-top: 1px;
  flex-shrink: 0;
}
.sd-privacy-title {
  font-size: 12.5px;
  font-weight: 700;
  color: var(--brand-dark);
  margin-bottom: 4px;
}
.sd-privacy ul {
  margin: 0;
  padding-left: 16px;
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.sd-privacy li {
  font-size: 11.5px;
  color: var(--text-2);
  line-height: 1.55;
}
.sd-privacy code {
  font-size: 11px;
  background: #e6f3ec;
  color: var(--brand-dark);
  padding: 1px 5px;
  border-radius: 4px;
  font-family: Consolas, Monaco, monospace;
}

.sd-test {
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 9px 12px;
  border-radius: 9px;
  font-size: 12.5px;
  line-height: 1.5;
}
.sd-test.ok {
  background: var(--brand-light);
  color: var(--brand-dark);
}
.sd-test.err {
  background: var(--danger-bg);
  color: var(--danger);
}

.sd-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.sd-foot-right {
  display: flex;
  gap: 8px;
}

@media (max-width: 1100px) {
  .sidebar { width: 68px; padding: 20px 10px 14px; }
  .brand-text, .nav-item span, .engine-info, .user-meta { display: none; }
  .nav-item { justify-content: center; }
  .nav-bar { display: none; }
  .content, .topbar { padding-left: 18px; padding-right: 18px; }
}
</style>
