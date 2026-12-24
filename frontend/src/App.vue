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
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  DataAnalysis, FirstAidKit, Setting, Bowl, ChatDotRound, SwitchButton,
} from '@element-plus/icons-vue'
import { useUserStore } from '@/stores/user'

const store = useUserStore()
const route = useRoute()
const router = useRouter()

const navItems = [
  { path: '/dashboard', label: '健康总览', icon: DataAnalysis, desc: '体检指标解读与饮食目标' },
  { path: '/health', label: '体检报告', icon: FirstAidKit, desc: '录入与查看历史体检数据' },
  { path: '/preferences', label: '口味偏好', icon: Setting, desc: '口味、忌口、过敏原与烹饪条件' },
  { path: '/meal-plan', label: '智能食谱', icon: Bowl, desc: 'LangGraph 多节点工作流生成周食谱' },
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
  padding: 9px 11px;
  border-radius: 9px;
  background: var(--brand-light);
  margin-bottom: 10px;
}
.engine-card.offline {
  background: #f4f6f5;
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

@media (max-width: 1100px) {
  .sidebar { width: 68px; padding: 20px 10px 14px; }
  .brand-text, .nav-item span, .engine-info, .user-meta { display: none; }
  .nav-item { justify-content: center; }
  .nav-bar { display: none; }
  .content, .topbar { padding-left: 18px; padding-right: 18px; }
}
</style>
