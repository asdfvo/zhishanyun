import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { resolve } from 'path'

// Vite 配置。关键有两条：
// 1. alias 里配 @ -> src，这样组件里可以写 import xx from '@/api'，
//    不用写 ../../api 这种一改目录就全崩的相对路径
// 2. proxy 把 /api 转发到后端 8000 端口。
//    开发时前端和后端是两个独立进程（5173 / 8000），
//    浏览器直接请求 8000 会被同源策略拦掉，代理就是让浏览器以为
//    "API 跟我同源"，从而绕过跨域限制。
//    这也是为什么后端必须配 CORS —— 生产环境没有 Vite 代理时要用。
export default defineConfig({
  plugins: [vue()],
  resolve: {
    alias: { '@': resolve(__dirname, 'src') }
  },
  server: {
    port: 5173,
    host: '127.0.0.1',
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
        // SSE 必须关掉代理缓冲，否则流式消息会被攒着一次性返回，
        // 进度条就变成了"卡住很久然后突然满格"
        configure: (proxy) => {
          proxy.on('proxyRes', (proxyRes) => {
            if (proxyRes.headers['content-type']?.includes('text/event-stream')) {
              proxyRes.headers['cache-control'] = 'no-cache'
            }
          })
        }
      }
    }
  }
})
