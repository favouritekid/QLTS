/**
 * SC1–SC3 (việc 1, lượt 1, bất biến I11) — trang `/login` khi lớp đầu web KHÔNG xác nhận được phiên.
 *
 * Proxy hỏi máy chủ mà không có câu trả lời dứt khoát (hết 3 giây, 5xx, lỗi mạng…) thì gắn request header
 * `x-qlts-session-check: unconfirmed`. Trang khi ấy KHÔNG được hiện ô đăng nhập (người dùng có thể vẫn đang đăng nhập — mời họ đăng
 * nhập lại là mời họ ghi đè phiên đang sống) và KHÔNG được làm gì sau lưng họ: không hẹn giờ, không tự thử lại, không gọi API,
 * không dọn state client, không đụng nhật ký refresh. Chỉ một câu và một nút "Thử lại" = tải lại trang (một lần hỏi mới).
 *
 * Đi qua ĐÚNG `LoginGate` (Server Component, `next/headers` giả) — thành phần `page.tsx` bọc trong `<Suspense>` (sửa theo CI: `next build`
 * với `cacheComponents` dừng khi `headers()` nằm ngoài `<Suspense>`). SC0 khoá chỗ nối `page.tsx` → `LoginGate`. Câu chữ và tên header
 * VIẾT TAY.
 */
import { Suspense } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

const st = vi.hoisted(() => ({ verdict: null as string | null }));

vi.mock("next/headers", () => ({
  headers: async () => new Headers(st.verdict === null ? {} : { "x-qlts-session-check": st.verdict }),
}));

// Hạ tầng router (jsdom không có app router) — `LoginForm` thật cần khi trang hiện ô đăng nhập.
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
  useSearchParams: () => new URLSearchParams(window.location.search),
  usePathname: () => "/login",
}));

// Theo dõi (không thay) hàm dọn state client: hàm THẬT vẫn chạy, ca chỉ đếm số lần gọi.
vi.mock("@/lib/auth/clear-client-auth-state", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/auth/clear-client-auth-state")>();
  return { ...actual, clearClientAuthState: vi.fn(actual.clearClientAuthState) };
});

import { clearClientAuthState } from "@/lib/auth/clear-client-auth-state";
import { setApiLoggedOut } from "@/lib/api/session-flags";
import { acquireRefreshLock } from "@/lib/api/refresh-coordination/lock";
import { selectJournalStore } from "@/lib/api/refresh-coordination/storage";
import { installFakeIdb, removeWebLocks } from "@/lib/api/refresh-coordination/test-harness";

import LoginPage from "./page";
import { LoginGate } from "./LoginGate";

const CAU_CHUA_XAC_NHAN = "Chưa xác nhận được phiên đăng nhập";
const T0 = 1_800_000_000_000;

const originalLocation = Object.getOwnPropertyDescriptor(window, "location");

/** Dựng phần theo request của trang như máy chủ Next: chờ Server Component `LoginGate` rồi vẽ cây nó trả. */
async function renderPage() {
  const tree = await LoginGate();
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={queryClient}>{tree}</QueryClientProvider>);
}

/** Nhật ký `ambiguous` — bản ghi đang CẤM mọi tab POST refresh. */
async function seedAmbiguousJournal() {
  const acquired = await acquireRefreshLock("gen-1", T0);
  if (acquired.status !== "acquired") throw new Error("không dựng được nhật ký");
  await acquired.handle.update({ phase: "in-flight" });
  await acquired.handle.update({ resultKind: "ambiguous" });
  await acquired.handle.release();
}

beforeEach(() => {
  st.verdict = null;
  window.localStorage.clear();
  installFakeIdb();
  removeWebLocks();
  setApiLoggedOut(false);
  window.history.replaceState({}, "", "/login");
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  if (originalLocation) Object.defineProperty(window, "location", originalLocation);
  else Reflect.deleteProperty(window, "location");
});

describe("trang /login — lớp đầu web chưa xác nhận được phiên (I11)", () => {
  it("SC0: page.tsx bọc đúng LoginGate trong <Suspense>; phần chờ KHÔNG có ô đăng nhập", () => {
    const tree = LoginPage();
    expect(tree.type).toBe(Suspense);
    expect(tree.props.children.type).toBe(LoginGate);
    render(<>{tree.props.fallback}</>);
    expect(screen.getByRole("status")).toBeTruthy();
    expect(screen.queryByLabelText(/tên đăng nhập/i)).toBeNull();
  });

  it("SC1: header unconfirmed ⇒ hiện câu \"Chưa xác nhận được phiên đăng nhập\", KHÔNG mount LoginForm", async () => {
    await seedAmbiguousJournal();
    window.history.replaceState({}, "", "/login?force_login=true");
    st.verdict = "unconfirmed";

    await renderPage();

    // Dấu DƯƠNG trước: trang đã vẽ xong nhánh "chưa xác nhận" — các khẳng định "không có" bên dưới mới có nghĩa.
    expect(await screen.findByText(CAU_CHUA_XAC_NHAN)).toBeTruthy();
    expect(screen.queryByLabelText(/tên đăng nhập/i)).toBeNull();
    expect(clearClientAuthState).not.toHaveBeenCalled();
    const store = await selectJournalStore();
    expect(await store!.read()).not.toBeNull();
  });

  it("SC2: không tự tải lại, không gọi API trong 60 s; mỗi lần bấm \"Thử lại\" = đúng một lần tải lại", async () => {
    st.verdict = "unconfirmed";
    const reload = vi.fn();
    const fetchSpy = vi.fn();
    vi.stubGlobal("fetch", fetchSpy);
    // Giữ `href` / `origin` hợp lệ: thư viện nào dựng URL từ `location.href` cũng không vỡ vì đối tượng giả.
    Object.defineProperty(window, "location", {
      configurable: true,
      writable: true,
      value: {
        reload,
        assign: vi.fn(),
        replace: vi.fn(),
        href: "http://localhost:3000/login",
        origin: "http://localhost:3000",
        pathname: "/login",
        search: "",
        hash: "",
      },
    });
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval", "Date"] });

    await renderPage();
    expect(screen.getByText(CAU_CHUA_XAC_NHAN)).toBeTruthy();

    await act(async () => {
      vi.advanceTimersByTime(60_000);
    });
    expect(reload).not.toHaveBeenCalled();
    expect(fetchSpy).not.toHaveBeenCalled();

    const nut = screen.getByRole("button", { name: "Thử lại" });
    fireEvent.click(nut);
    fireEvent.click(nut);
    expect(reload).toHaveBeenCalledTimes(2);
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("SC3: không có header ⇒ LoginForm như cũ", async () => {
    st.verdict = null;

    await renderPage();

    expect(await screen.findByLabelText(/tên đăng nhập/i)).toBeTruthy();
    expect(screen.queryByText(CAU_CHUA_XAC_NHAN)).toBeNull();
  });
});
