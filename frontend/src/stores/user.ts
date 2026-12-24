/**
 * 用户状态（Pinia）。
 *
 * 存三样东西：token、当前用户、最近一次的健康分析。
 *
 * 为什么健康分析也放全局：
 * 控制台、食谱页、对话页都要用"风险等级/目标热量"这些数据，
 * 如果每个页面各自请求一次，切来切去会重复打接口。
 * 放在 store 里缓存一份，页面按需刷新，省事又快。
 */
import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import api, { type HealthAnalysis, type UserInfo } from '@/api'

export const useUserStore = defineStore('user', () => {
  const token = ref<string>(localStorage.getItem('nutri_token') || '')
  const user = ref<UserInfo | null>(null)
  const analysis = ref<HealthAnalysis | null>(null)
  const systemInfo = ref<any>(null)
  const loading = ref(false)

  const isLoggedIn = computed(() => !!token.value && !!user.value)
  const userId = computed(() => user.value?.id || 0)

  /** 解析令牌里的 uid，用于刷新页面时先无条件恢复用户 */
  function _uidFromToken(t: string): number | null {
    try {
      const body = t.split('.')[0]
      // base64url 解码时要把 - _ 换回去，并补齐长度
      const json = atob(body.replace(/-/g, '+').replace(/_/g, '/'))
      return JSON.parse(json).uid ?? null
    } catch {
      return null
    }
  }

  /** 登录成功后统一落盘 */
  function _applyAuth(data: { token: string; user: UserInfo }) {
    token.value = data.token
    user.value = data.user
    localStorage.setItem('nutri_token', data.token)
    localStorage.setItem('nutri_uid', String(data.user.id))
  }

  async function login(username: string, password: string) {
    const data = await api.login({ username, password })
    _applyAuth(data)
    await fetchAnalysis()
    return data
  }

  async function register(payload: any) {
    const data = await api.register(payload)
    _applyAuth(data)
    return data
  }

  /**
   * 刷新页面时恢复登录态。
   *
   * 这里不用 /auth/me 验证 token 是否还有效，而是先按 token 里的 uid 直接拉用户 ——
   * 因为 token 是我们自己签的，本地场景下过期概率极低，
   * 少一次网络请求能让首屏快一点。真失效了后面接口会报 401，自然就跳登录了。
   */
  async function restore() {
    if (!token.value) return
    const uid = _uidFromToken(token.value)
    if (!uid) { logout(); return }

    try {
      user.value = await api.getUser(uid)
      await fetchAnalysis()
    } catch {
      logout()
    }
  }

  /** 拉一次健康分析（没体检数据时后端也会返回一份基于身高体重的默认结果） */
  async function fetchAnalysis() {
    if (!user.value) return
    try {
      analysis.value = await api.getAnalysis(user.value.id)
    } catch {
      analysis.value = null
    }
  }

  async function fetchSystemInfo() {
    try {
      systemInfo.value = await api.systemInfo()
    } catch {
      systemInfo.value = null
    }
  }

  function logout() {
    token.value = ''
    user.value = null
    analysis.value = null
    localStorage.removeItem('nutri_token')
    localStorage.removeItem('nutri_uid')
  }

  return {
    token, user, analysis, systemInfo, loading, isLoggedIn, userId,
    login, register, restore, fetchAnalysis, fetchSystemInfo, logout,
  }
})
