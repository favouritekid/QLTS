// src/components/layouts/dashboard/Header.test.tsx
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, act, within } from "@/test/utils/test-utils";
import { navigationConfig } from "@/lib/config/navigation";
import {
  filterNavigationByPath,
  filterNavigationByServerPermissions,
  flattenNavigation,
} from "@/lib/navigation/visibility";
import { DONG_CHUP, hrefChup, vaiCuaDong } from "@/test/menu-chup-may-chu";
import { Header, TOP_NAV_LINKS } from "./Header";

// ── Mocks ──────────────────────────────────────────────────────────

// useAuth - controls user role for TopNav permission tests
const mockUser = { id: 1, username: "test", email: "t@t.com", role: "officer" };
vi.mock("@/hooks/useAuth", () => ({
  useAuth: vi.fn(() => ({ user: mockUser })),
}));
// Codex L2 lượt 1 Q1: chuỗi lọc đọc người qua hook NHẸ `useSessionUser` (cùng luật `useAuth().user`, không còn gọi `useAuth`)
// ⇒ giả theo CHÍNH `useAuth` giả ở trên (kể cả `mockReturnValue` từng ca) — một nguồn người cho tệp này.
vi.mock("@/hooks/useSessionUser", async () => {
  const { useAuth: giaAuth } = await import("@/hooks/useAuth");
  return { useSessionUser: () => giaAuth().user ?? null };
});
import { useAuth } from "@/hooks/useAuth";
const mockUseAuth = vi.mocked(useAuth);

// R121.2 / L3b: TopNav lọc qua `useVisibleNavigation` (lớp đường → danh sách máy chủ). Lớp đường chạy THẬT
// (`useAppNavigation` + `lib/navigation/visibility.ts` + `lib/auth/route-access.ts`). Danh sách máy chủ giả lập: có người ⇒
// `ready` với ĐÚNG dòng bản chụp của vai (`src/test/menu-chup-may-chu.ts`; `st.dong` chọn dòng khác, vd. Quản lý chưa gán đơn
// vị); không người ⇒ `idle` như hook thật. Tầng máy chủ thật có test riêng (`useNavigationPermissions.test.tsx`,
// `useVisibleNavigation.quyen-may-chu.test.tsx`).
const st = vi.hoisted(() => ({ dong: null as string | null }));
vi.mock("@/hooks/useNavigationPermissions", async () => {
  const { hrefChup } = await import("@/test/menu-chup-may-chu");
  return {
    useNavigationPermissions: (user: { role?: string | null } | null) => ({
      permission: user ? { status: "ready", hrefs: new Set(hrefChup(st.dong ?? String(user.role))) } : { status: "idle" },
      retry: () => {},
    }),
  };
});
vi.mock("next/navigation", () => ({ usePathname: () => "/leads", useRouter: () => ({ push: () => {} }) }));

// useCommandPalette
vi.mock("@/hooks/useCommandPalette", () => ({
  useCommandPalette: vi.fn(() => ({
    isOpen: false,
    open: vi.fn(),
    close: vi.fn(),
    toggle: vi.fn(),
    query: "",
    setQuery: vi.fn(),
    filteredItems: [],
    executeCommand: vi.fn(),
  })),
}));

// useUIStore
vi.mock("@/lib/stores/ui.store", () => ({
  useUIStore: vi.fn(() => ({
    isSidebarCollapsed: false,
    toggleSidebar: vi.fn(),
  })),
}));

// SecurityBanner
vi.mock("@/components/layouts/SecurityBanner", () => ({
  useShouldShowSecurityBanner: vi.fn(() => false),
  SECURITY_BANNER_HEIGHT: 40,
}));

// ThemeToggle & NotificationDropdown - lightweight stubs
vi.mock("@/components/ui/theme-toggle", () => ({
  ThemeToggle: () => <div data-testid="theme-toggle" />,
}));
vi.mock("@/components/notifications/NotificationDropdown", () => ({
  NotificationDropdown: () => <div data-testid="notification-dropdown" />,
}));
vi.mock("@/components/leads/AppointmentReminder", () => ({
  AppointmentReminder: () => <div data-testid="appointment-reminder" />,
}));

// ── Helpers ────────────────────────────────────────────────────────

function setUserRole(role: string) {
  mockUseAuth.mockReturnValue({
    user: { ...mockUser, role },
  } as ReturnType<typeof useAuth>);
}

function setPlatform(platform: string) {
  Object.defineProperty(navigator, "platform", {
    value: platform,
    writable: true,
    configurable: true,
  });
}

// ── Tests ──────────────────────────────────────────────────────────

describe("Header", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    st.dong = null;
    mockUseAuth.mockReturnValue({
      user: { ...mockUser, role: "officer" },
    } as ReturnType<typeof useAuth>);
    setPlatform("Win32");
  });

  // ── Fix 1: Text revert ────────────────────────────────────────

  describe("Dashboard label", () => {
    it('should display "Bảng điều khiển" without personalized text', () => {
      // R121.2: lối tắt "Bảng điều khiển" (/dashboard) chỉ hiện cho vai thấy mục ấy ở thanh bên (Admin).
      setUserRole("admin");
      render(<Header />);
      expect(screen.getByText("Bảng điều khiển")).toBeInTheDocument();
      expect(screen.queryByText(/của Hà/)).not.toBeInTheDocument();
    });
  });

  // ── Fix 3: Permission-based admin nav ─────────────────────────

  describe("TopNav admin link visibility", () => {
    it("R121.2: cán bộ thấy 'Lead' (mục thanh bên của cán bộ) nhưng KHÔNG thấy 'Bảng điều khiển' (/dashboard không có trong thanh bên cán bộ)", () => {
      render(<Header />);
      expect(screen.getByText("Lead")).toBeInTheDocument();
      expect(screen.queryByText("Bảng điều khiển")).not.toBeInTheDocument();
    });

    it('should hide "Người dùng" link for officer role', () => {
      setUserRole("officer");
      render(<Header />);
      expect(screen.queryByText("Người dùng")).not.toBeInTheDocument();
    });

    it('should hide "Người dùng" link for user role', () => {
      setUserRole("user");
      render(<Header />);
      expect(screen.queryByText("Người dùng")).not.toBeInTheDocument();
    });

    it('should show "Người dùng" link for admin role', () => {
      setUserRole("admin");
      render(<Header />);
      expect(screen.getByText("Người dùng")).toBeInTheDocument();
    });

    it('should show "Người dùng" link for manager role', () => {
      setUserRole("manager");
      render(<Header />);
      expect(screen.getByText("Người dùng")).toBeInTheDocument();
    });

    it('should hide "Người dùng" link when user is null', () => {
      mockUseAuth.mockReturnValue({
        user: null,
      } as ReturnType<typeof useAuth>);
      render(<Header />);
      expect(screen.queryByText("Người dùng")).not.toBeInTheDocument();
    });
  });

  // ── R121.2: thanh đầu trang KHỚP thanh bên (một nguồn) ─────────────

  describe("R121.2 — lối tắt thanh đầu trang khớp thanh bên cho từng vai", () => {
    /** href lối tắt đang hiện trên thanh đầu trang. */
    const loiTat = () =>
      within(screen.getByRole("navigation", { name: "Lối tắt" }))
        .queryAllByRole("link")
        .map((a) => a.getAttribute("href"));

    // Bảng kỳ vọng VIẾT TAY (không dẫn xuất từ mã). R126 (thu hẹp theo phiếu đọc production 03-12): "Danh sách lead" chỉ còn
    // Admin / Quản lý / cán bộ ⇒ lối tắt "Lead" của Kế toán, Cộng tác viên, vai "user" biến mất (cũ: R121 giữ "Lead" cho mọi vai).
    // L3b: cùng kết quả, nay do máy chủ không trả `/leads` cho ba vai ấy (bản chụp), và lớp đường bỏ `/admin/users` của Cán bộ.
    it.each<[string, string[]]>([
      ["admin", ["/dashboard", "/leads", "/admin/users"]],
      ["manager", ["/leads", "/admin/users"]], // owner 05-12 (a): Quản lý không còn mục `/dashboard` (R122 cũ: có) — rẽ sang /dashboard/officer
      ["accountant", []], // R126 (cũ: ["/leads"])
      ["officer", ["/leads"]],
      ["collaborator", []], // R126 (cũ: ["/leads"])
      ["user", []], // R126 (cũ: ["/leads"])
    ])("vai %s ⇒ lối tắt %j", (role, mongDoi) => {
      setUserRole(role);
      render(<Header />);
      expect(loiTat()).toEqual(mongDoi);
    });

    it.each(["admin", "manager", "accountant", "officer", "collaborator", "user"])(
      "vai %s: mỗi lối tắt hiện ⇔ mục cùng href đang hiện ở thanh bên (cùng hàm lọc)",
      (role) => {
        setUserRole(role);
        render(<Header />);
        const thanhBen = new Set(
          flattenNavigation(
            filterNavigationByServerPermissions(filterNavigationByPath(navigationConfig.groups, role), {
              status: "ready",
              hrefs: new Set(hrefChup(role)),
            }),
          ).map((i) => i.href),
        );
        expect(loiTat()).toEqual(TOP_NAV_LINKS.map((l) => l.href).filter((h) => thanhBen.has(h)));
      },
    );
  });

  // ── F-L3b-9 (thay khối R126): UI ⊆ máy chủ ───────────────

  describe("F-L3b-9 — thanh đầu trang không có lối tắt tới mục máy chủ KHÔNG trả (mỗi dòng bản chụp)", () => {
    // Sau L3b giao diện không còn luật vai ⇒ "vai X không thấy Y" chỉ còn nghĩa "máy chủ không trả Y cho X" (hoặc lớp đường chặn).
    // Bảng cấm viết tay còn MỘT bản ở máy chủ, khoá với bản chụp bằng ca 6c.
    const cacLoiTat = () =>
      within(screen.getByRole("navigation", { name: "Lối tắt" }))
        .queryAllByRole("link")
        .map((a) => a.getAttribute("href"));

    it.each([...DONG_CHUP])("dòng %s: mọi lối tắt đang hiện đều nằm trong danh sách máy chủ trả", (dong) => {
      st.dong = dong;
      setUserRole(vaiCuaDong(dong));
      render(<Header />);
      const mayChu = hrefChup(dong);
      for (const href of cacLoiTat()) {
        expect(mayChu, `dòng ${dong} — lối tắt ${href}`).toContain(href);
      }
    });

    it("đối chứng dương: dòng Admin thấy ĐỦ ba lối tắt; dòng user (máy chủ chỉ trả /notifications) thấy 0 — phép đo không xanh rỗng", () => {
      setUserRole("admin");
      const { unmount } = render(<Header />);
      expect(cacLoiTat()).toEqual(TOP_NAV_LINKS.map((l) => l.href));
      unmount();
      setUserRole("user");
      render(<Header />);
      expect(cacLoiTat()).toEqual([]);
    });
  });

  // ── Fix 4: OS-aware keyboard shortcut ─────────────────────────

  describe("Keyboard shortcut display", () => {
    it('should show "Ctrl+" on Windows', async () => {
      setPlatform("Win32");
      render(<Header />);

      // useEffect runs after render — flush it
      await act(async () => {});

      expect(screen.getByText("Ctrl+")).toBeInTheDocument();
      expect(screen.queryByText("⌘")).not.toBeInTheDocument();
    });

    it('should show "Ctrl+" on Linux', async () => {
      setPlatform("Linux x86_64");
      render(<Header />);
      await act(async () => {});

      expect(screen.getByText("Ctrl+")).toBeInTheDocument();
    });

    it('should show "⌘" on macOS', async () => {
      setPlatform("MacIntel");
      render(<Header />);
      await act(async () => {});

      expect(screen.getByText("⌘")).toBeInTheDocument();
      expect(screen.queryByText("Ctrl+")).not.toBeInTheDocument();
    });

    it('should show "⌘" on iPad', async () => {
      setPlatform("iPad");
      render(<Header />);
      await act(async () => {});

      expect(screen.getByText("⌘")).toBeInTheDocument();
    });
  });

  // ── Fix 5: No scale classes ───────────────────────────────────

  describe("Search button styling", () => {
    it("should not have scale transform classes", () => {
      render(<Header />);
      const searchButton = screen.getByRole("button", {
        name: "Tìm kiếm trang và thao tác",
      });

      expect(searchButton.className).not.toMatch(/scale-/);
    });

    it("should have hover:shadow-md for visual feedback", () => {
      render(<Header />);
      const searchButton = screen.getByRole("button", {
        name: "Tìm kiếm trang và thao tác",
      });

      expect(searchButton.className).toContain("hover:shadow-md");
    });
  });

  // ── General structure ─────────────────────────────────────────

  describe("Structure", () => {
    it("should render sidebar toggle button with aria-label", () => {
      render(<Header />);
      expect(
        screen.getByRole("button", { name: "Bật/tắt thanh bên" })
      ).toBeInTheDocument();
    });

    it("should render theme toggle and notification dropdown", () => {
      render(<Header />);
      expect(screen.getByTestId("theme-toggle")).toBeInTheDocument();
      expect(screen.getByTestId("notification-dropdown")).toBeInTheDocument();
    });
  });
});
