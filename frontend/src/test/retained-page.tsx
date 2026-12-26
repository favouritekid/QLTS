/**
 * Dựng một trang trong điều kiện thật của Next.js khi bật `cacheComponents`:
 *
 * - địa chỉ nằm trong context ở gốc ứng dụng, đổi là mọi trang vẽ lại theo;
 * - rời trang thì trang bị ẩn chứ không bị gỡ, nên vẫn bị vẽ theo địa chỉ của trang mới.
 *
 * Dùng kèm:
 *   vi.mock("next/navigation", async () => (await import("@/test/retained-page")).navigation);
 */
import { act } from "@testing-library/react";
import {
  Activity,
  createContext,
  type ReactNode,
  Suspense,
  use,
  useSyncExternalStore,
} from "react";

import { renderWithAppCache } from "@/test/utils/test-utils";

const Address = createContext("");
const useAddress = () => new URL(use(Address));

const listeners = new Set<() => void>();
const replaceState = window.history.replaceState.bind(window.history);
window.history.replaceState = (...args) => {
  replaceState(...args);
  listeners.forEach((listener) => listener());
};
const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => listeners.delete(listener);
};

export const navigation = {
  useRouter: () => ({ push: () => {} }),
  usePathname: () => useAddress().pathname,
  useSearchParams: () => useAddress().searchParams,
};

/** Địa chỉ đổi, như khi theo một liên kết. */
export const goTo = (address: string) =>
  act(() => window.history.replaceState(null, "", address));

function App({
  path,
  children,
  elsewhere,
}: {
  path: string;
  children: ReactNode;
  elsewhere: ReactNode;
}) {
  const href = useSyncExternalStore(subscribe, () => window.location.href);
  const isShowing = new URL(href).pathname === path;
  return (
    <Address value={href}>
      <Activity mode={isShowing ? "visible" : "hidden"}>
        <Suspense>{children}</Suspense>
      </Activity>
      {!isShowing && elsewhere}
    </Address>
  );
}

/**
 * Dựng trang ở đường dẫn của nó. Sang đường dẫn khác thì trang bị ẩn, `elsewhere` hiện ra.
 */
export const renderAt = (
  path: string,
  page: ReactNode,
  elsewhere: ReactNode = null,
) =>
  act(async () =>
    renderWithAppCache(
      <App path={path} elsewhere={elsewhere}>
        {page}
      </App>,
    ),
  );
