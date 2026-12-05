// @vitest-environment jsdom
/**
 * Form đổi mật khẩu — nút hiện / ẩn mật khẩu (owner 05-12: "không có hiển thị mật khẩu để
 * người dùng kiểm tra mật khẩu đã nhập đúng chưa").
 *
 * Cùng hình thức với trang đăng nhập và hộp thoại đặt mật khẩu (`LoginForm`,
 * `SetPasswordDialog`): MỖI ô một nút riêng (trạng thái hiện nằm trong từng ô), nút `type="button"`,
 * `aria-label` "Hiện mật khẩu" / "Ẩn mật khẩu". Kỳ vọng viết TAY, không dẫn xuất từ mã.
 *
 * Mỗi ca MỘT bất biến; ba ô chạy bằng `it.each` nên mỗi ô là một ca riêng — biến thể phá chỉ một ô
 * (vd. bỏ nút ở ô "Mật khẩu hiện tại") đỏ đúng ca của ô ấy.
 */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

const searchState = vi.hoisted(() => ({ query: "" }));
const authState = vi.hoisted(() => ({
  user: null as null | { password_reset_required?: boolean },
}));
const changePassword = vi.hoisted(() => vi.fn());
const getActiveSessions = vi.hoisted(() =>
  vi.fn(async () => ({ total: 1, sessions: [] })),
);

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
  useSearchParams: () => new URLSearchParams(searchState.query),
  usePathname: () => "/settings",
}));

vi.mock("@/hooks/useAuth", () => ({
  useAuth: () => ({ changePassword, isLoading: false, user: authState.user }),
}));

vi.mock("@/lib/api/sessions", () => ({ getActiveSessions }));

import { ChangePasswordForm } from "./ChangePasswordForm";

// Ba ô của form, theo thứ tự trên màn hình. `autoComplete` là giá trị TRƯỚC khi thêm nút (giữ nguyên).
const FIELDS = [
  { ten: "Mật khẩu hiện tại", autoComplete: "current-password" },
  { ten: "Mật khẩu mới", autoComplete: "new-password" },
  { ten: "Xác nhận mật khẩu mới", autoComplete: "new-password" },
] as const;

const SHOW_LABEL = "Hiện mật khẩu";
const HIDE_LABEL = "Ẩn mật khẩu";

// Mật khẩu hợp lệ theo schema của form (≥ 12 ký tự, hoa, thường, số, ký tự đặc biệt) và khác mật khẩu cũ.
const OLD_PASSWORD = "MatKhauCu123@x";
const NEW_PASSWORD = "Abcdefghij1@";

function renderForm() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <ChangePasswordForm />
    </QueryClientProvider>,
  );
}

function inputOf(ten: string): HTMLInputElement {
  return screen.getByLabelText(ten) as HTMLInputElement;
}

/** Nút nằm CÙNG khung với ô nhập (không dò theo thứ tự nút trên trang). */
function toggleOf(ten: string): HTMLButtonElement {
  const wrapper = inputOf(ten).parentElement as HTMLElement;
  return within(wrapper).getByRole("button") as HTMLButtonElement;
}

beforeEach(() => {
  searchState.query = "";
  authState.user = { password_reset_required: false };
  getActiveSessions.mockImplementation(async () => ({ total: 1, sessions: [] }));
});

describe("ChangePasswordForm — nút hiện / ẩn mật khẩu", () => {
  it.each(FIELDS)('ô "$ten": mặc định ẩn mật khẩu (type=password)', ({ ten }) => {
    renderForm();

    expect(inputOf(ten).type).toBe("password");
  });

  it.each(FIELDS)('ô "$ten": bấm nút ⇒ hiện mật khẩu (type=text)', async ({ ten }) => {
    const user = userEvent.setup();
    renderForm();

    await user.click(toggleOf(ten));

    expect(inputOf(ten).type).toBe("text");
  });

  it.each(FIELDS)(
    'ô "$ten": nhãn nút là "Hiện mật khẩu", bấm xong đổi thành "Ẩn mật khẩu"',
    async ({ ten }) => {
      const user = userEvent.setup();
      renderForm();
      expect(toggleOf(ten).getAttribute("aria-label")).toBe(SHOW_LABEL);

      await user.click(toggleOf(ten));

      expect(toggleOf(ten).getAttribute("aria-label")).toBe(HIDE_LABEL);
    },
  );

  it.each(FIELDS)('ô "$ten": bấm lần hai ⇒ ẩn lại (type=password)', async ({ ten }) => {
    const user = userEvent.setup();
    renderForm();

    await user.click(toggleOf(ten));
    // Tiền điều kiện (chống ca xanh rỗng): lần bấm đầu thật sự đã hiện.
    expect(inputOf(ten).type).toBe("text");
    await user.click(toggleOf(ten));

    expect(inputOf(ten).type).toBe("password");
  });

  it.each(FIELDS)(
    'bấm nút của ô "$ten" ⇒ hai ô còn lại vẫn ẩn (trạng thái riêng từng ô)',
    async ({ ten }) => {
      const user = userEvent.setup();
      renderForm();

      await user.click(toggleOf(ten));
      // Tiền điều kiện (chống ca xanh rỗng): ô được bấm thật sự đã hiện.
      expect(inputOf(ten).type).toBe("text");

      const conLai = FIELDS.filter((f) => f.ten !== ten).map((f) => inputOf(f.ten).type);
      expect(conLai).toEqual(["password", "password"]);
    },
  );

  it.each(FIELDS)('ô "$ten": nút có type="button"', ({ ten }) => {
    renderForm();

    expect(toggleOf(ten).getAttribute("type")).toBe("button");
  });

  it.each(FIELDS)('ô "$ten": bấm nút KHÔNG gửi form', async ({ ten }) => {
    const user = userEvent.setup();
    renderForm();
    const form = inputOf(ten).closest("form") as HTMLFormElement;
    const onSubmit = vi.fn((e: Event) => e.preventDefault());
    form.addEventListener("submit", onSubmit);

    await user.click(toggleOf(ten));

    expect(onSubmit).not.toHaveBeenCalled();
  });

  it("đối chứng của ca trên: bấm nút 'Đổi Mật Khẩu' (submit thật) ⇒ bắt được sự kiện gửi form", async () => {
    const user = userEvent.setup();
    renderForm();
    const form = inputOf("Mật khẩu hiện tại").closest("form") as HTMLFormElement;
    const onSubmit = vi.fn((e: Event) => e.preventDefault());
    form.addEventListener("submit", onSubmit);

    await user.click(screen.getByRole("button", { name: "Đổi Mật Khẩu" }));

    expect(onSubmit).toHaveBeenCalledTimes(1);
  });

  it.each(FIELDS)('ô "$ten": autoComplete giữ nguyên, kể cả sau khi bấm nút', async ({ ten, autoComplete }) => {
    const user = userEvent.setup();
    renderForm();

    await user.click(toggleOf(ten));

    expect(inputOf(ten).getAttribute("autocomplete")).toBe(autoComplete);
  });

  it.each(FIELDS)('ô "$ten": bấm nút không làm mất giá trị đã gõ', async ({ ten }) => {
    const user = userEvent.setup();
    renderForm();
    await user.type(inputOf(ten), "GiaTri-Da-Go-1@");

    await user.click(toggleOf(ten));

    expect(inputOf(ten).value).toBe("GiaTri-Da-Go-1@");
  });

  it("luồng đổi mật khẩu không đổi: điền hợp lệ khi ba ô đang hiện, xác nhận ⇒ gọi changePassword đúng ba giá trị", async () => {
    const user = userEvent.setup();
    renderForm();
    await user.type(inputOf("Mật khẩu hiện tại"), OLD_PASSWORD);
    await user.type(inputOf("Mật khẩu mới"), NEW_PASSWORD);
    await user.type(inputOf("Xác nhận mật khẩu mới"), NEW_PASSWORD);
    for (const { ten } of FIELDS) await user.click(toggleOf(ten));

    await user.click(screen.getByRole("button", { name: "Đổi Mật Khẩu" }));
    await user.click(await screen.findByRole("button", { name: "Có, Đổi Mật Khẩu" }));

    expect(changePassword).toHaveBeenCalledTimes(1);
    expect(changePassword.mock.calls[0][0]).toEqual({
      old_password: OLD_PASSWORD,
      new_password: NEW_PASSWORD,
      confirm_new_password: NEW_PASSWORD,
    });
  });
});

describe("ChangePasswordForm — chế độ bị buộc đổi mật khẩu cũng có nút hiện / ẩn", () => {
  it("URL ?forced=true ⇒ cả ba ô đều có nút 'Hiện mật khẩu'", () => {
    searchState.query = "forced=true";

    renderForm();

    expect(screen.getAllByRole("button", { name: SHOW_LABEL })).toHaveLength(3);
  });

  it("vào thẳng /settings nhưng user mang cờ buộc đổi ⇒ cả ba ô đều có nút 'Hiện mật khẩu'", () => {
    authState.user = { password_reset_required: true };

    renderForm();

    expect(screen.getAllByRole("button", { name: SHOW_LABEL })).toHaveLength(3);
  });

  it.each(FIELDS)('URL ?forced=true, ô "$ten": bấm nút ⇒ hiện mật khẩu (type=text)', async ({ ten }) => {
    searchState.query = "forced=true";
    const user = userEvent.setup();
    renderForm();

    await user.click(toggleOf(ten));

    expect(inputOf(ten).type).toBe("text");
  });
});
