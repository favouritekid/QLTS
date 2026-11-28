// src/lib/api/refresh-coordination/login-hold.ts
/**
 * KHOÁ ĐĂNG NHẬP dùng chung giữa tab (gói C R42, owner 28-11-2026, Codex E2 + E1;
 * kèm quy tắc thứ tự kỷ nguyên của R41 / Codex Z2).
 *
 * Vì sao: `Set-Cookie` là việc của TRÌNH DUYỆT, không phải của JavaScript. Một
 * `POST /auth/refresh` của tài khoản A gửi TRƯỚC lúc đăng nhập B mà về SAU sẽ
 * ghi đè cookie của B — bỏ qua phản hồi ở JS không ngăn được. Nên đăng nhập
 * phải CHỜ mọi refresh đang bay xong, và không refresh mới nào được mở cho tới
 * khi đăng nhập xong.
 *
 * Cơ chế: một "khoá" nằm NGAY TRONG nhật ký refresh (`loginHoldUntil` +
 * `loginHoldId` trên bản ghi), đặt / gỡ trong `withJournalMutex` — tức cùng
 * mutex với việc giành khoá refresh, ở CẢ HAI nhánh:
 *  - Web Locks: mutex là Web Lock `qlts-refresh-coordination` mà leader refresh
 *    giữ SUỐT lúc POST ⇒ chờ được mutex = refresh đang bay đã xong;
 *  - không Web Locks (chỉ IDB): mutex là giao dịch `mutate()`; refresh đang bay
 *    nhận ra bằng lease còn hạn chưa có kết quả ⇒ chờ (thăm dò) tới khi xong.
 * Khoá còn hạn ⇒ `inspect()` trả `busy`, `supersede` không xoá ⇒ không tab nào
 * POST refresh trong lúc đăng nhập.
 *
 * Giới hạn chờ `LOGIN_LOCK_WAIT_MS` (25 s = hạn lease 20 s + 5 s): hết giờ mà
 * vẫn có refresh đang bay ⇒ FAIL-CLOSED: KHÔNG gửi đăng nhập (người dùng thấy
 * lỗi chung và thử lại). Không có kho nhật ký (`unavailable`) ⇒ được đăng nhập
 * không khoá: không kho thì refresh ở MỌI tab cũng fail-closed `no-store` (không
 * POST), nên chẳng có `Set-Cookie` nào để đua.
 *
 * 🔑 QUY TẮC THỨ TỰ (R41 / Z2 — hai lần đăng nhập đồng thời):
 *  1. Khoá là ĐỘC QUYỀN giữa tab: lần đăng nhập thứ hai chờ lần thứ nhất gỡ
 *     khoá (commit hoặc release) ⇒ hai POST đăng nhập không bao giờ bay cùng
 *     lúc ⇒ cookie của lần SAU luôn là cookie áp SAU.
 *  2. Kỷ nguyên chỉ được ghi trong `commit()`, TRONG mutex, và chỉ khi khoá vẫn
 *     là của CHÍNH lần đăng nhập này (`loginHoldId` khớp) — cùng giao dịch đó
 *     gỡ khoá. Lần sau chỉ giành được khoá SAU khi giao dịch này xong, nên kỷ
 *     nguyên của lần sau luôn ghi SAU.
 *  3. Callback của một lần đăng nhập về muộn (khoá đã hết hạn và lần khác đã
 *     giành / đã commit) thấy khoá KHÔNG còn của mình ⇒ `lost`: không ghi kỷ
 *     nguyên, không mở phiên. POST đăng nhập có `timeout` 30 s < hạn khoá 60 s,
 *     nên ca này chỉ còn khi đồng hồ nhảy.
 */
import type { JournalRecord } from "./types";
import { hasLiveLoginHold, newCoordinationId, withJournalMutex } from "./lock";
import { getCSRFGeneration } from "../csrf";
import { writeNewLoginEpoch } from "../session-flags";

/** Hạn của khoá đăng nhập. Phải LỚN HƠN `LOGIN_REQUEST_TIMEOUT_MS`. */
export const LOGIN_HOLD_TTL_MS = 60_000;
/** `timeout` của POST đăng nhập / xác minh MFA — để phản hồi không về sau khi khoá hết hạn. */
export const LOGIN_REQUEST_TIMEOUT_MS = 30_000;
/** Chờ refresh đang bay / lần đăng nhập khác tối đa chừng này rồi fail-closed. */
export const LOGIN_LOCK_WAIT_MS = 25_000;
const LOGIN_LOCK_POLL_MS = 250;

export interface LoginHold {
  /** Đăng nhập KHÔNG mở phiên (hỏng, hoặc mới tới bước MFA): gỡ khoá, trả nhật ký như cũ. */
  release(): Promise<void>;
  /**
   * Đăng nhập xong (cookie mới đã áp, phản hồi đã nhận): TRONG mutex, nếu khoá
   * còn là của mình ⇒ ghi kỷ nguyên mới (kèm id người dùng) + dọn nhật ký
   * (đúng nghĩa `login-success` của `lifecycle.ts`) + gỡ khoá, nguyên tử.
   */
  commit(userId: number | null): Promise<"committed" | "lost" | "failed">;
}

export type LoginHoldAcquire =
  | { status: "held"; hold: LoginHold }
  /** Hết `waitMs` mà refresh / lần đăng nhập khác vẫn đang chạy ⇒ KHÔNG gửi đăng nhập. */
  | { status: "timeout" }
  /** Không có kho nhật ký ⇒ không refresh nào POST được ⇒ đăng nhập không cần khoá. */
  | { status: "unavailable" };

function isHoldPlaceholder(record: JournalRecord): boolean {
  return record.loginHoldId !== undefined && record.attemptId === record.loginHoldId;
}

/** Có refresh đang giữ lease mà chưa có kết quả (sắp / đang POST)? */
function hasLiveRefreshLease(record: JournalRecord, now: number): boolean {
  return record.resultKind === undefined && record.until > now && !isHoldPlaceholder(record);
}

function placeHold(
  current: JournalRecord | null,
  now: number,
  holdId: string,
): { next: JournalRecord | null; placed: boolean } {
  if (current && hasLiveLoginHold(current, now) && current.loginHoldId !== holdId) {
    return { next: current, placed: false };
  }
  if (current && hasLiveRefreshLease(current, now)) {
    return { next: current, placed: false };
  }
  const until = now + LOGIN_HOLD_TTL_MS;
  if (!current || isHoldPlaceholder(current)) {
    // Bản ghi GIỮ CHỖ: `acquired` còn hạn ⇒ cả mã CŨ (chưa biết khoá đăng nhập,
    // lúc đang triển khai) cũng thấy `busy`. `generationBefore` = csrf hiện tại
    // để `supersede` của mã cũ thấy "cùng thế hệ" và không xoá nó.
    return {
      next: {
        attemptId: holdId,
        owner: holdId.slice(0, 8),
        phase: "acquired",
        generationBefore: getCSRFGeneration(),
        until,
        updatedAt: now,
        loginHoldUntil: until,
        loginHoldId: holdId,
      },
      placed: true,
    };
  }
  // Bản ghi đang có (kết quả / lệnh cấm của nó GIỮ NGUYÊN): chỉ gắn khoá.
  return { next: { ...current, loginHoldUntil: until, loginHoldId: holdId }, placed: true };
}

function withoutHold(record: JournalRecord): JournalRecord {
  const rest = { ...record };
  delete rest.loginHoldUntil;
  delete rest.loginHoldId;
  return rest;
}

function makeLoginHold(holdId: string): LoginHold {
  let done = false;
  return {
    async release() {
      if (done) return;
      done = true;
      // Hỏng thì khoá tự hết hạn sau tối đa `LOGIN_HOLD_TTL_MS`.
      await withJournalMutex(
        async (store) => {
          await store.mutate((current) => {
            if (!current || current.loginHoldId !== holdId) return current;
            if (isHoldPlaceholder(current)) return null;
            return withoutHold(current);
          });
        },
        { timeoutMs: LOGIN_LOCK_WAIT_MS },
      ).catch(() => undefined);
    },

    async commit(userId) {
      if (done) return "lost";
      done = true;
      let outcome: "committed" | "lost" = "lost";
      const result = await withJournalMutex(
        async (store) => {
          await store.mutate((current) => {
            const ours = current !== null && current.loginHoldId === holdId;
            if (!ours) {
              outcome = "lost";
              return current;
            }
            // Quy tắc thứ tự, bước 2: ghi kỷ nguyên TRONG mutex, khi khoá còn là
            // của mình. Lỗi storage ⇒ kỷ nguyên "không biết" ở mọi tab (fail-
            // closed ở mọi chỗ so), đăng nhập vẫn xong.
            writeNewLoginEpoch(userId);
            outcome = "committed";
            // Dọn nhật ký = `login-success`: cookie mới đã áp, mọi bản ghi của
            // phiên trước (kể cả lệnh cấm `reauth` cố ý giữ) hết ý nghĩa.
            return null;
          });
        },
        { timeoutMs: LOGIN_LOCK_WAIT_MS },
      );
      if (!result.ok) return "failed";
      return outcome;
    },
  };
}

/**
 * Giành khoá đăng nhập: chờ (thăm dò) tới khi không còn refresh đang bay và
 * không còn lần đăng nhập nào khác giữ khoá, tối đa `waitMs`.
 */
export async function acquireLoginHold(
  opts: { waitMs?: number } = {},
): Promise<LoginHoldAcquire> {
  const waitMs = opts.waitMs ?? LOGIN_LOCK_WAIT_MS;
  const deadline = Date.now() + waitMs;
  const holdId = newCoordinationId();

  for (;;) {
    const remaining = deadline - Date.now();
    if (remaining <= 0) return { status: "timeout" };

    let placed = false;
    const result = await withJournalMutex(
      async (store) => {
        await store.mutate((current) => {
          const verdict = placeHold(current, Date.now(), holdId);
          placed = verdict.placed;
          return verdict.next;
        });
      },
      { timeoutMs: remaining },
    );
    if (!result.ok) {
      return result.timedOut ? { status: "timeout" } : { status: "unavailable" };
    }
    if (placed) return { status: "held", hold: makeLoginHold(holdId) };

    await new Promise((r) =>
      setTimeout(r, Math.max(0, Math.min(LOGIN_LOCK_POLL_MS, deadline - Date.now()))),
    );
  }
}
