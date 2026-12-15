/**
 * Việc 1 lượt 2 (I16 / I18 / W4.4) — dấu "người đang hiện" và CHẾ ĐỘ CHUYỂN PHIÊN.
 *
 * Lượt 1 bỏ việc xoá cookie ở lớp đầu web: rời trang vì phiên đổi / mất (`/login?force_login=true`) giờ có thể đáp xuống trang
 * chủ của một phiên KHÁC đang sống (tab khác đã đăng nhập người khác). Kho phiên (`auth-storage`, dùng chung mọi tab) có thể
 * còn người CŨ ⇒ giao diện không được tin nó cho tới khi `/users/me` trả lời.
 *
 *  - Mọi lối rời trang vì phiên đổi / mất ghi dấu `sessionStorage.qlts_shown_user` = id người đang hiện ("?" khi không biết)
 *    TRƯỚC khi kho bị dọn (`clearClientAuthState`, listener kỷ nguyên, đăng nhập lệch danh tính, hai màn Bảo mật, trang làm
 *    mới chế độ `csrf=1`).
 *  - Tài liệu đọc dấu MỘT lần (lần hỏi đầu tiên) ⇒ có dấu = đang ở chế độ chuyển: `pickSessionUser` bỏ người trong kho, chỉ
 *    tin `/users/me` trong bộ đệm. Ghi dấu trong chính tài liệu (chuyển trong ứng dụng) cũng bật chế độ ngay.
 *  - `ProfileClient` lấy dấu (một lần) để báo "Phiên đăng nhập đã chuyển sang tài khoản khác." khi người mới khác người cũ.
 *  - Trang đăng nhập kết thúc chế độ (`endSessionSwitch`) — người dùng sắp tự đăng nhập, không còn "người cũ" nào để tránh.
 *
 * W4.4 — hai lần dọn liên tiếp không được làm mất id đã biết: lần dọn sau thấy kho rỗng (lần trước đã dọn) ⇒ giữ id của dấu
 * đang có, TRỪ KHI dấu ấy đã được dùng để báo (không hồi sinh một lời báo đã hiện).
 *
 * Tệp này KHÔNG nhập hook React: nó nằm trên đường nhập của máy chủ (`clear-client-auth-state` → `lib/api/client` →
 * `lib/utils` → Server Component), mà `next build` từ chối `useSyncExternalStore` trong Server Component. Hook đọc chế độ
 * chuyển ở `hooks/useSessionSwitchPending.ts`.
 */
import { useAuthStore } from "@/lib/stores/auth.store";

export const SHOWN_USER_KEY = "qlts_shown_user";
const UNKNOWN_MARK = "?";

interface SwitchState {
  /** Đang ở chế độ chuyển phiên: không tin người trong kho chung. */
  pending: boolean;
  /** Id người đang hiện lúc rời trang (null = không biết). */
  prevId: number | null;
  /** Dấu đã được dùng (đã báo hoặc đã quyết không báo). */
  taken: boolean;
}

const IDLE: SwitchState = { pending: false, prevId: null, taken: false };

let state: SwitchState | null = null;
const listeners = new Set<() => void>();

function parseMark(raw: string): number | null {
  if (!/^\d+$/.test(raw)) return null;
  const n = Number(raw);
  return Number.isSafeInteger(n) ? n : null;
}

/** Đọc dấu MỘT lần cho tài liệu này. Bộ nhớ ném ⇒ như không có dấu. */
function fromStorageOnce(): SwitchState {
  if (typeof window === "undefined") return IDLE;
  let raw: string | null = null;
  try {
    raw = window.sessionStorage.getItem(SHOWN_USER_KEY);
  } catch {
    raw = null;
  }
  if (raw === null) return IDLE;
  return { pending: true, prevId: parseMark(raw), taken: false };
}

function current(): SwitchState {
  if (typeof window === "undefined") return IDLE;
  if (state === null) state = fromStorageOnce();
  return state;
}

function writeMark(value: string): void {
  try {
    window.sessionStorage.setItem(SHOWN_USER_KEY, value);
  } catch {
    // Bộ nhớ chặn: chế độ trong tài liệu này vẫn bật; tài liệu sau không biết ⇒ như hôm nay.
  }
}

function removeMark(): void {
  try {
    window.sessionStorage.removeItem(SHOWN_USER_KEY);
  } catch {
    // như trên
  }
}

function emit(): void {
  for (const listener of listeners) listener();
}

/**
 * Ghi dấu "người đang hiện" và bật chế độ chuyển trong tài liệu này. Gọi TRƯỚC khi kho bị dọn và TRƯỚC khi điều hướng.
 * `id` không phải số nguyên ⇒ giữ id của dấu đang có (nếu chưa dùng), không thì "?".
 */
export function rememberShownUser(id: unknown): void {
  if (typeof window === "undefined") return;
  const s = current();
  const n = typeof id === "number" && Number.isInteger(id) ? id : null;
  const known = n ?? (s.taken ? null : s.prevId);
  writeMark(known === null ? UNKNOWN_MARK : String(known));
  state = { pending: true, prevId: known, taken: false };
  emit();
}

/** Như `rememberShownUser`, với người đang ở trong kho phiên. Không bao giờ ném. */
export function rememberShownUserFromStore(): void {
  try {
    rememberShownUser(useAuthStore.getState().user?.id);
  } catch {
    // Kho hỏng / bị thay: không ghi được dấu thì thôi — các lớp chặn khác vẫn chạy.
  }
}

export function isSessionSwitchPending(): boolean {
  return current().pending;
}

/** Đăng ký nghe chế độ chuyển phiên đổi (cho `useSyncExternalStore` ở `hooks/useSessionSwitchPending.ts`). */
export function subscribeSessionSwitch(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/**
 * Lấy id người đang hiện lúc rời trang — MỘT lần: lần sau trả `null`. Xoá dấu khỏi bộ nhớ (tải lại không báo lại) nhưng KHÔNG
 * tắt chế độ chuyển: kho chung vẫn có thể còn người cũ.
 */
export function takeShownUserMark(): number | null {
  if (typeof window === "undefined") return null;
  const s = current();
  if (s.taken) return null;
  state = { ...s, taken: true };
  removeMark();
  emit();
  return s.prevId;
}

/** Trang đăng nhập: kết thúc chế độ chuyển, xoá dấu. */
export function endSessionSwitch(): void {
  if (typeof window === "undefined") return;
  state = { pending: false, prevId: null, taken: true };
  removeMark();
  emit();
}

/** Chỉ cho test: quên trạng thái của tài liệu và xoá dấu (không báo người nghe). */
export function _resetSessionSwitchForTests(): void {
  state = null;
  if (typeof window !== "undefined") removeMark();
}
