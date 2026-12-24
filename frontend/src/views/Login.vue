<template>
  <div class="login-page">
    <!-- 左侧品牌区：不放无意义的插图，放"这个系统到底做什么"的三条硬信息 -->
    <section class="brand-side">
      <div class="brand-inner">
        <div class="logo-row">
          <div class="logo-mark">🥗</div>
          <span class="logo-text">智膳云</span>
        </div>

        <h1 class="slogan">
          读懂你的体检单，<br />
          再决定今天吃什么。
        </h1>
        <p class="slogan-sub">
          基于 LangGraph 多节点工作流：先按临床标准判定体检指标，
          再检索营养学知识库，最后生成一份能落地的七天食谱 —— 并且自己检查合不合格。
        </p>

        <ul class="feature-list">
          <li v-for="f in features" :key="f.title">
            <div class="f-icon">{{ f.icon }}</div>
            <div>
              <div class="f-title">{{ f.title }}</div>
              <div class="f-desc">{{ f.desc }}</div>
            </div>
          </li>
        </ul>

        <div class="stat-row">
          <div v-for="s in stats" :key="s.label" class="stat">
            <div class="stat-val num">{{ s.value }}</div>
            <div class="stat-label">{{ s.label }}</div>
          </div>
        </div>
      </div>
    </section>

    <!-- 右侧表单区 -->
    <section class="form-side">
      <div class="form-card fade-up">
        <div class="form-head">
          <h2>{{ mode === 'login' ? '欢迎回来' : '创建账号' }}</h2>
          <p>{{ mode === 'login' ? '登录后查看你的专属饮食方案' : '填写基础信息，30 秒完成' }}</p>
        </div>

        <!-- 登录 -->
        <el-form
          v-if="mode === 'login'"
          :model="loginForm"
          label-position="top"
          @submit.prevent="handleLogin"
        >
          <el-form-item label="用户名">
            <el-input v-model="loginForm.username" size="large" placeholder="请输入用户名" :prefix-icon="User" />
          </el-form-item>
          <el-form-item label="密码">
            <el-input
              v-model="loginForm.password"
              type="password"
              size="large"
              show-password
              placeholder="请输入密码"
              :prefix-icon="Lock"
              @keyup.enter="handleLogin"
            />
          </el-form-item>
          <el-button
            type="primary"
            size="large"
            class="submit-btn"
            :loading="loading"
            @click="handleLogin"
          >
            登录
          </el-button>
        </el-form>

        <!-- 注册 -->
        <el-form
          v-else
          :model="regForm"
          label-position="top"
          @submit.prevent="handleRegister"
        >
          <div class="grid-2">
            <el-form-item label="用户名">
              <el-input v-model="regForm.username" placeholder="2-50 个字符" />
            </el-form-item>
            <el-form-item label="密码">
              <el-input v-model="regForm.password" type="password" show-password placeholder="至少 4 位" />
            </el-form-item>
          </div>

          <div class="grid-3">
            <el-form-item label="性别">
              <el-select v-model="regForm.gender" placeholder="选择">
                <el-option label="男" value="male" />
                <el-option label="女" value="female" />
              </el-select>
            </el-form-item>
            <el-form-item label="年龄">
              <el-input-number v-model="regForm.age" :min="1" :max="120" controls-position="right" style="width:100%" />
            </el-form-item>
            <el-form-item label="身高 (cm)">
              <el-input-number v-model="regForm.height_cm" :min="50" :max="250" controls-position="right" style="width:100%" />
            </el-form-item>
          </div>

          <el-form-item label="体重 (kg)">
            <el-input-number v-model="regForm.weight_kg" :min="20" :max="300" :precision="1" controls-position="right" style="width:100%" />
          </el-form-item>

          <el-button
            type="primary"
            size="large"
            class="submit-btn"
            :loading="loading"
            @click="handleRegister"
          >
            注册并进入
          </el-button>
        </el-form>

        <div class="switch-row">
          <span>{{ mode === 'login' ? '还没有账号？' : '已经有账号了？' }}</span>
          <a @click="toggleMode">{{ mode === 'login' ? '立即注册' : '返回登录' }}</a>
        </div>

        <div class="demo-tip">
          <el-icon><InfoFilled /></el-icon>
          <span>演示账号：<b>zhangwei</b> / <b>123456</b></span>
        </div>
      </div>
    </section>
  </div>
</template>

<script setup lang="ts">
import { reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { User, Lock, InfoFilled } from '@element-plus/icons-vue'
import { useUserStore } from '@/stores/user'

const router = useRouter()
const store = useUserStore()

const mode = ref<'login' | 'register'>('login')
const loading = ref(false)

const loginForm = reactive({ username: '', password: '' })
const regForm = reactive({
  username: '', password: '',
  gender: 'male' as string,
  age: 35, height_cm: 172, weight_kg: 70,
})

const features = [
  { icon: '🩺', title: '指标按临床标准判定', desc: '血糖、血脂、血压、尿酸、肝功逐项对照指南切点，不靠模型猜' },
  { icon: '📚', title: '答案有出处', desc: '内置营养学知识库，每条建议都能追溯到具体依据' },
  { icon: '✅', title: '食谱会自我质检', desc: '生成后自动核对热量、蛋白、钠与禁忌，不合格自动重做' },
]

const stats = [
  { value: '7', label: '节点工作流' },
  { value: '29', label: '知识条目' },
  { value: '5', label: '慢病饮食策略' },
]

function toggleMode() {
  mode.value = mode.value === 'login' ? 'register' : 'login'
}

async function handleLogin() {
  if (!loginForm.username || !loginForm.password) {
    ElMessage.warning('请输入用户名和密码')
    return
  }
  loading.value = true
  try {
    await store.login(loginForm.username, loginForm.password)
    ElMessage.success('登录成功')
    router.push('/dashboard')
  } catch (e: any) {
    ElMessage.error(e.message || '登录失败')
  } finally {
    loading.value = false
  }
}

async function handleRegister() {
  if (!regForm.username || !regForm.password) {
    ElMessage.warning('请填写用户名和密码')
    return
  }
  if (regForm.username.length < 2 || regForm.password.length < 4) {
    ElMessage.warning('用户名至少 2 位，密码至少 4 位')
    return
  }
  loading.value = true
  try {
    await store.register({ ...regForm })
    ElMessage.success('注册成功，开始录入体检数据吧')
    router.push('/health')
  } catch (e: any) {
    ElMessage.error(e.message || '注册失败')
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.login-page {
  display: flex;
  height: 100vh;
  background: #fff;
}

/* ---------------- 左侧 ---------------- */
.brand-side {
  width: 52%;
  background:
    radial-gradient(1100px 600px at 12% 6%, rgba(63, 179, 127, .30), transparent 62%),
    radial-gradient(800px 500px at 88% 92%, rgba(47, 158, 110, .22), transparent 60%),
    linear-gradient(158deg, #1a4a38 0%, #14382b 45%, #0f2b21 100%);
  color: #eaf5ef;
  display: flex;
  align-items: center;
  padding: 56px 64px;
  position: relative;
  overflow: hidden;
}

/* 一层极淡的网格，增加"技术感"但不抢内容 */
.brand-side::after {
  content: '';
  position: absolute;
  inset: 0;
  background-image:
    linear-gradient(rgba(255,255,255,.028) 1px, transparent 1px),
    linear-gradient(90deg, rgba(255,255,255,.028) 1px, transparent 1px);
  background-size: 46px 46px;
  pointer-events: none;
}

.brand-inner {
  position: relative;
  z-index: 1;
  max-width: 460px;
}

.logo-row {
  display: flex;
  align-items: center;
  gap: 11px;
  margin-bottom: 40px;
}
.logo-mark {
  width: 40px;
  height: 40px;
  border-radius: 11px;
  background: rgba(255, 255, 255, .12);
  border: 1px solid rgba(255, 255, 255, .16);
  display: grid;
  place-items: center;
  font-size: 20px;
}
.logo-text {
  font-size: 15px;
  font-weight: 600;
  letter-spacing: .3px;
}

.slogan {
  font-size: 34px;
  line-height: 1.38;
  font-weight: 700;
  margin: 0 0 18px;
  letter-spacing: -.6px;
}
.slogan-sub {
  font-size: 13.5px;
  line-height: 1.85;
  color: rgba(234, 245, 239, .70);
  margin: 0 0 38px;
}

.feature-list {
  list-style: none;
  padding: 0;
  margin: 0 0 40px;
  display: flex;
  flex-direction: column;
  gap: 20px;
}
.feature-list li {
  display: flex;
  gap: 13px;
  align-items: flex-start;
}
.f-icon {
  width: 34px;
  height: 34px;
  border-radius: 9px;
  background: rgba(255, 255, 255, .09);
  border: 1px solid rgba(255, 255, 255, .10);
  display: grid;
  place-items: center;
  font-size: 15px;
  flex-shrink: 0;
}
.f-title {
  font-size: 13.5px;
  font-weight: 600;
  margin-bottom: 3px;
}
.f-desc {
  font-size: 12px;
  color: rgba(234, 245, 239, .60);
  line-height: 1.65;
}

.stat-row {
  display: flex;
  gap: 0;
  border-top: 1px solid rgba(255, 255, 255, .10);
  padding-top: 22px;
}
.stat {
  flex: 1;
  border-right: 1px solid rgba(255, 255, 255, .08);
  padding-right: 16px;
}
.stat:last-child { border-right: none; }
.stat-val {
  font-size: 24px;
  font-weight: 700;
  color: #6fd3a4;
  letter-spacing: -.5px;
}
.stat-label {
  font-size: 11.5px;
  color: rgba(234, 245, 239, .55);
  margin-top: 1px;
}

/* ---------------- 右侧 ---------------- */
.form-side {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 40px;
  background: var(--bg);
}

.form-card {
  width: 100%;
  max-width: 400px;
  background: #fff;
  border: 1px solid var(--line);
  border-radius: 18px;
  padding: 34px 32px 26px;
  box-shadow: 0 1px 2px rgba(28,43,38,.04), 0 20px 46px -24px rgba(28,43,38,.22);
}

.form-head { margin-bottom: 24px; }
.form-head h2 {
  margin: 0;
  font-size: 22px;
  font-weight: 700;
  letter-spacing: -.4px;
}
.form-head p {
  margin: 5px 0 0;
  font-size: 12.5px;
  color: var(--text-3);
}

.grid-2 {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 0 14px;
}
.grid-3 {
  display: grid;
  grid-template-columns: 1fr 1fr 1fr;
  gap: 0 12px;
}

.submit-btn {
  width: 100%;
  margin-top: 6px;
  height: 44px;
  font-size: 14.5px;
  font-weight: 600;
  letter-spacing: .5px;
}

.switch-row {
  text-align: center;
  margin-top: 18px;
  font-size: 12.5px;
  color: var(--text-3);
}
.switch-row a {
  color: var(--brand);
  font-weight: 600;
  cursor: pointer;
  margin-left: 4px;
}
.switch-row a:hover { text-decoration: underline; }

.demo-tip {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  margin-top: 16px;
  padding-top: 15px;
  border-top: 1px dashed var(--line);
  font-size: 11.5px;
  color: var(--text-3);
}
.demo-tip b { color: var(--text-2); }

:deep(.el-form-item__label) {
  font-size: 12.5px;
  color: var(--text-2);
  padding-bottom: 4px;
}

@media (max-width: 960px) {
  .brand-side { display: none; }
  .form-side { padding: 24px; }
}
</style>
