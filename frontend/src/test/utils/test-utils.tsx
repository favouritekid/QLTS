/**
 * Test Utilities
 * Reusable testing utilities and custom render functions
 */

import { ReactElement, ReactNode } from "react";
import { render, RenderOptions } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { onTestFinished } from "vitest";

import { QUERY_DEFAULTS } from "@/lib/query-defaults";

// Create a test query client with default options
function createTestQueryClient() {
  return new QueryClient({
    defaultOptions: {
      queries: {
        // Disable retries in tests
        retry: false,
        // Disable caching in tests
        gcTime: 0,
      },
      mutations: {
        // Disable retries in tests
        retry: false,
      },
    },
    // logger: {
    //   log: console.log,
    //   warn: console.warn,
    //   // Suppress errors in tests
    //   error: () => {},
    // },
  });
}

// Custom render with providers
interface AllProvidersProps {
  children: ReactNode;
}

function AllProviders({ children }: AllProvidersProps) {
  const testQueryClient = createTestQueryClient();

  return <QueryClientProvider client={testQueryClient}>{children}</QueryClientProvider>;
}

function customRender(ui: ReactElement, options?: Omit<RenderOptions, "wrapper">) {
  return render(ui, { wrapper: AllProviders, ...options });
}

/**
 * Dựng với bộ nhớ đệm như trong ứng dụng: số vừa tải còn dùng lại trong 5 phút, và giữ
 * nguyên qua các lần vẽ lại.
 *
 * `render` ở trên coi số nào cũng cũ ngay, nên ca "mở lại thì hỏi lại máy chủ" vẫn xanh cả
 * khi màn hình quên hỏi lại.
 */
export function renderWithAppCache(
  ui: ReactElement,
  options?: Omit<RenderOptions, "wrapper">,
) {
  const client = new QueryClient({
    defaultOptions: {
      ...QUERY_DEFAULTS,
      // Thử lại chỉ làm ca chờ lâu hơn.
      queries: { ...QUERY_DEFAULTS.queries, retry: false },
    },
  });
  onTestFinished(() => client.clear());
  return render(ui, {
    wrapper: ({ children }: AllProvidersProps) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
    ...options,
  });
}

// Re-export everything from @testing-library/react
export * from "@testing-library/react";

// Override render with custom render
export { customRender as render };

// Export test query client creator
export { createTestQueryClient };
