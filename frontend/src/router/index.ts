/**
 * 路由表 + 登录守卫。
 *
 * 守卫的作用很实际：用户在未登录状态直接输网址访问 /meal-plan，
 * 不该看到一个"加载失败"的空壳，而应该被送回登录页。
 */
import { createRouter, createWebHistory } from 'vue-router'
import { useUserStore } from '@/stores/user'

const routes = [
  { path: '/login', name: 'login', component: () => import('@/views/Login.vue'), meta: { public: true } },
  { path: '/', redirect: '/dashboard' },
  { path: '/dashboard', name: 'dashboard', component: () => import('@/views/Dashboard.vue') },
  { path: '/health', name: 'health', component: () => import('@/views/HealthReport.vue') },
  { path: '/preferences', name: 'preferences', component: () => import('@/views/Preferences.vue') },
  { path: '/meal-plan', name: 'mealPlan', component: () => import('@/views/MealPlan.vue') },
  { path: '/meal-plan/:id', name: 'mealPlanDetail', component: () => import('@/views/MealPlanDetail.vue') },
  { path: '/chat', name: 'chat', component: () => import('@/views/Chat.vue') },
  { path: '/:pathMatch(.*)*', redirect: '/dashboard' },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
  // 切页面时滚回顶部，否则从长页面切到短页面会停在中间
  scrollBehavior: () => ({ top: 0 }),
})

router.beforeEach(async (to) => {
  const store = useUserStore()

  // 首次进入且有 token 但还没有用户信息，先恢复登录态
  if (store.token && !store.user) {
    await store.restore()
  }

  if (!to.meta.public && !store.isLoggedIn) {
    return { path: '/login', query: { redirect: to.fullPath } }
  }
  // 已登录还去登录页，直接送回控制台
  if (to.path === '/login' && store.isLoggedIn) {
    return '/dashboard'
  }
  return true
})

export default router
