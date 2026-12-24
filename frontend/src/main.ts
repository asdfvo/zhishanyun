/**
 * 应用入口。
 *
 * 三件事：挂 Element Plus、挂 Pinia、挂路由。
 * 顺序不能乱 —— 路由守卫里要用 store，所以 Pinia 必须在 router 之前安装。
 */
import { createApp } from 'vue'
import ElementPlus from 'element-plus'
import 'element-plus/dist/index.css'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import * as ElementPlusIconsVue from '@element-plus/icons-vue'
import { createPinia } from 'pinia'

import App from './App.vue'
import router from './router'
import './styles/global.css'

const app = createApp(App)

// 全局注册所有图标。真实项目里按需引入更省体积，
// 但这里图标用得比较分散，全量注册省得每次手动 import
for (const [key, component] of Object.entries(ElementPlusIconsVue)) {
  app.component(key, component)
}

app.use(createPinia())
app.use(router)
app.use(ElementPlus, { locale: zhCn })   // 中文包，否则分页器、日期选择器都是英文

app.mount('#app')
