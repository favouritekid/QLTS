import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'
import path from 'path'

// Ba project (Vitest 4 `test.projects`, gói socket sau đăng nhập 11-12-2026):
//  - `jsdom`: MỌI tệp test như trước, cùng `setupFiles` (MSW, matchMedia…).
//  - `node`: CHỈ `*.node.test.ts` — ca tích hợp với máy chủ thật (vd máy chủ
//    socket.io thật trên cổng loopback). KHÔNG nạp `setupFiles`: `setup.ts`
//    chạm `window` ngay khi nạp và bật MSW chặn mạng.
//  - `react-compiler`: CHỈ `*.compiled.test.tsx`, chạy mã ĐÃ QUA React Compiler như
//    bản dựng production (`next.config.ts`: `reactCompiler: !isDev`). Lỗi "màn hình
//    giữ giá trị cũ" chỉ lộ ở đây: hai project kia chạy mã chưa biên dịch.
//
// ⚠️ `extends: true` nạp lại CHÍNH tệp này rồi gộp cấu hình của project theo
// kiểu `mergeConfig` của Vite — mảng bị NỐI, không thay. Vì vậy `environment`,
// `setupFiles`, `include`, `exclude` CHỈ được khai trong từng project, không ở
// cấp gốc: để ở gốc thì project `node` thừa hưởng `setupFiles` và mọi `include`
// của `jsdom`. Các thiết lập dùng chung (globals, timeout, mock…) ở gốc.
const TEST_INCLUDE = 'src/**/*.{test,spec}.{js,mjs,cjs,ts,mts,cts,jsx,tsx}'
const NODE_TEST_INCLUDE = 'src/**/*.node.test.ts'
const COMPILED_TEST_INCLUDE = 'src/**/*.compiled.test.tsx'

const TEST_EXCLUDE = [
  'node_modules',
  'dist',
  '.next',
  'coverage',
  '**/*.config.*',
  // Playwright E2E specs use `@playwright/test` API, incompatible with vitest
  // (FU PR-CO-1: surfaced when full vitest run added at PR gate)
  'src/test/e2e/**',
]

export default defineConfig({
  plugins: [react()],
  test: {
    // Coverage configuration
    coverage: {
      provider: 'v8',
      reporter: ['text', 'json', 'html', 'lcov'],
      exclude: [
        'node_modules/',
        'src/test/',
        '**/*.d.ts',
        '**/*.config.*',
        '**/mockData',
        'dist/',
        '.next/',
      ],
      // Coverage thresholds
      thresholds: {
        lines: 80,
        functions: 80,
        branches: 80,
        statements: 80,
      },
    },

    // Global test settings
    globals: true,

    // Test timeout
    testTimeout: 10000,

    // Hooks timeout
    hookTimeout: 10000,

    // Mock reset before each test
    mockReset: true,

    // Clear mocks before each test
    clearMocks: true,

    // Restore mocks after each test
    restoreMocks: true,

    projects: [
      {
        extends: true,
        test: {
          name: 'jsdom',
          // Test environment
          environment: 'jsdom',
          // Setup files
          setupFiles: ['./src/test/setup.ts'],
          // Include patterns
          include: [TEST_INCLUDE],
          // Exclude patterns — cùng danh sách cũ, cộng tệp của hai project kia.
          exclude: [...TEST_EXCLUDE, '**/*.node.test.ts', '**/*.compiled.test.tsx'],
        },
      },
      {
        extends: true,
        test: {
          name: 'node',
          environment: 'node',
          include: [NODE_TEST_INCLUDE],
          exclude: TEST_EXCLUDE,
        },
      },
      {
        extends: true,
        // Nối thêm vào `react()` ở gốc; bản ở gốc không có plugin babel nên không biên dịch gì.
        plugins: [react({ babel: { plugins: ['babel-plugin-react-compiler'] } })],
        test: {
          name: 'react-compiler',
          environment: 'jsdom',
          setupFiles: ['./src/test/setup.ts'],
          include: [COMPILED_TEST_INCLUDE],
          exclude: TEST_EXCLUDE,
        },
      },
    ],
  },

  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
    },
  },
})
