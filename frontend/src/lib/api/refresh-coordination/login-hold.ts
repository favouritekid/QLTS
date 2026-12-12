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
 * Giới hạn chờ `LOGIN_LOCK_WAIT_MS` (25 s = hạn lease 20 s + 5 s), tính TỪ ĐẦU
 * — bao cả bước chọn kho và nhánh chỉ IndexedDB (R48, `withJournalMutex`): hết
 * giờ mà vẫn có refresh đang bay ⇒ FAIL-CLOSED: KHÔNG gửi đăng nhập (người
 * dùng thấy lỗi chung và thử lại).
 *
 * Ba lý do không giành được khoá, xử lý KHÁC nhau (R48, Codex Q3 + F4):
 *  - `timeout` — hết giờ ⇒ không gửi;
 *  - `error` — CÓ kho mà lỗi (mở IDB hỏng, giao dịch hỏng, Web Locks hỏng):
 *    có thể chỉ là lỗi TẠM của tab này, tab khác vẫn có thể đang có refresh
 *    bay ⇒ không chứng minh được "không có `Set-Cookie` nào để đua" ⇒ KHÔNG
 *    gửi, báo thử lại;
 *  - `unavailable` — trình duyệt KHÔNG CÓ kho nào theo cấu tạo (không có
 *    IndexedDB và không dùng được `localStorage` + Web Locks). Được đăng nhập
 *    không khoá, vì đây là thuộc tính của TRÌNH DUYỆT, như nhau ở MỌI tab cùng
 *    origin: refresh ở mọi tab cũng gặp đúng ô đó và fail-closed `no-store`
 *    trước khi POST (`acquireRefreshLock` → `unavailable`), nên không có
 *    refresh nào đang bay, không có `Set-Cookie` nào để đua.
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
import type { JournalRecord, JournalStore } from "./types";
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
   *
   * R48: `committed` trả kèm ĐÚNG mã kỷ nguyên vừa ghi (`null` khi storage
   * chặn ghi) — dấu phiên của lần đăng nhập này, để người gọi kiểm lại sau mỗi
   * lần chờ (`login-exchange.ts`).
   */
  commit(userId: number | null): Promise<LoginHoldCommit>;
}

export type LoginHoldCommit =
  | { status: "committed"; epoch: string | null }
  | { status: "lost" }
  | { status: "failed" };

export type LoginHoldAcquire =
  | { status: "held"; hold: LoginHold }
  /** Hết `waitMs` mà refresh / lần đăng nhập khác vẫn đang chạy ⇒ KHÔNG gửi đăng nhập. */
  | { status: "timeout" }
  /** CÓ kho mà lỗi (R48) ⇒ KHÔNG gửi đăng nhập. */
  | { status: "error" }
  /** Trình duyệt KHÔNG CÓ kho nào ⇒ không refresh nào POST được ⇒ đăng nhập không cần khoá. */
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
      if (done) return { status: "lost" };
      done = true;
      const state: { outcome: LoginHoldCommit } = { outcome: { status: "lost" } };
      const result = await withJournalMutex(
        async (store) => {
          await store.mutate((current) => {
            const ours = current !== null && current.loginHoldId === holdId;
            if (!ours) {
              state.outcome = { status: "lost" };
              return current;
            }
            // Quy tắc thứ tự, bước 2: ghi kỷ nguyên TRONG mutex, khi khoá còn là
            // của mình. Lỗi storage ⇒ kỷ nguyên "không biết" ở mọi tab (fail-
            // closed ở mọi chỗ so), đăng nhập vẫn xong.
            const epoch = writeNewLoginEpoch(userId);
            state.outcome = { status: "committed", epoch };
            // Dọn nhật ký = `login-success`: cookie mới đã áp, mọi bản ghi của
            // phiên trước (kể cả lệnh cấm `reauth` cố ý giữ) hết ý nghĩa.
            return null;
          });
        },
        { timeoutMs: LOGIN_LOCK_WAIT_MS },
      );
      if (!result.ok) return { status: "failed" };
      return state.outcome;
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

    const attempt: { placed: boolean; mutation: Promise<unknown> | null } = {
      placed: false,
      mutation: null,
    };
    const result = await withJournalMutex(
      async (store) => {
        attempt.mutation = store.mutate((current) => {
          const verdict = placeHold(current, Date.now(), holdId);
          attempt.placed = verdict.placed;
          return verdict.next;
        });
        await attempt.mutation;
      },
      { timeoutMs: remaining },
    );
    if (!result.ok) {
      if (result.timedOut) {
        // Hết giờ khi giao dịch đặt khoá ĐÃ bắt đầu (không huỷ được): nếu về
        // sau nó vẫn đặt được khoá thì gỡ ngay — không ai dùng khoá này, để
        // nguyên là chặn refresh và lần đăng nhập kế tiếp tới hết hạn 60 s.
        void attempt.mutation
          ?.then(() => (attempt.placed ? makeLoginHold(holdId).release() : undefined))
          .catch(() => undefined);
        return { status: "timeout" };
      }
      // R48 / Codex Q3 + F4: chỉ "không có kho nào theo cấu tạo" mới được đăng
      // nhập không khoá; CÓ kho mà lỗi ⇒ fail-closed (xem đầu tệp).
      return result.noStore ? { status: "unavailable" } : { status: "error" };
    }
    if (attempt.placed) return { status: "held", hold: makeLoginHold(holdId) };

    await new Promise((r) =>
      setTimeout(r, Math.max(0, Math.min(LOGIN_LOCK_POLL_MS, deadline - Date.now()))),
    );
  }
}

/**
 * Kết quả đọc khoá đăng nhập từ ngoài mutex (`probeLoginHold`).
 *
 *  - `held`: khoá còn hạn — một lần đăng nhập đang chạy;
 *  - `unresolved` (lượt 4, T1): bản ghi VẪN mang dấu khoá (`loginHoldId`) mà khoá đã HẾT HẠN — lần đăng nhập ấy chưa
 *    `commit()` (commit xoá cả bản ghi) cũng chưa `release()` (release gỡ dấu khoá). Kết cục KHÔNG RÕ: có thể phản hồi
 *    đăng nhập đã về (cookie mới đã áp) rồi tab treo / chết trước bước ghi kỷ nguyên;
 *  - `free`: không có dấu khoá nào — không ai đang đăng nhập, hoặc lần đăng nhập đã kết thúc đúng lối (commit / release);
 *  - `unknown`: không đọc được.
 */
export type LoginHoldProbe = "held" | "unresolved" | "free" | "unknown";

/**
 * Gói socket việc 1 lượt 3 (B — Codex Q-1 PHẢI-ĐO, owner 12-12-2026): có lần đăng nhập nào, ở BẤT KỲ tab nào, đang giữ khoá
 * đăng nhập không — tức đang ở quãng "cookie mới có thể đã áp, kỷ nguyên mới CHƯA ghi".
 *
 * Người dùng: hẹn giờ đăng xuất trễ (`lib/auth/delayed-force-login.ts`), ngay trước khi rời trang. Ở quãng nói trên, kỷ
 * nguyên đăng nhập chưa đổi nên các luật không thấy lần đăng nhập mới; khoá là tín hiệu DUY NHẤT dùng chung giữa tab cho
 * quãng ấy. Lượt 5 (owner 12-12-2026, "để máy chủ kiểm cookie"): hẹn giờ không còn bước `force_login` — mọi lối rời trang
 * tải route kiểm phiên (`lib/auth/session-check-path.ts`); khoá `held` vẫn làm hẹn giờ hoãn (không đưa tab vào chuỗi kiểm
 * phiên đúng lúc cookie có thể đổi), còn `unresolved` / `free` / `unknown` hẹn giờ đọc như nhau. Thứ tự trong `commit()` làm phép đọc này đủ: kỷ nguyên được ghi TRƯỚC khi khoá được gỡ, trong
 * cùng một lượt `mutate` ⇒ ai đọc khoá thấy "free" rồi mới đọc kỷ nguyên sẽ thấy kỷ nguyên mới, trừ khi lần đăng nhập ấy chưa
 * bắt đầu.
 *
 * Lượt 4 (T1, owner 12-12-2026): khoá HẾT HẠN không còn được đọc thành `free`. Hết hạn chỉ nói "không ai còn quyền giữ
 * khoá", KHÔNG nói lần đăng nhập đã kết thúc ra sao — cùng nguyên tắc với `inspect()` của `lock.ts` (hạn của lease không
 * nói gì về kết quả). Còn dấu khoá ⇒ `unresolved`. (Lượt 4 dùng giá trị này để giữ cookie; từ lượt 5 hẹn giờ không còn
 * lối xoá cookie nên không đọc riêng nó nữa — hàm vẫn trả đủ bốn giá trị.)
 *
 * Giới hạn: một lần giành khoá / attempt refresh MỚI ghi đè bản ghi (khoá mới, hoặc bản ghi refresh không mang dấu khoá)
 * thì dấu của lần đăng nhập cũ mất theo — đọc sau đó ra `held` / `free` theo bản ghi mới. (Lượt 4b K1 — hẹn giờ nhớ đã
 * thấy dấu khoá — bỏ ở lượt 5 cùng lý do trên.)
 *
 * Chỉ ĐỌC, không qua mutex (không chờ, không ghi gì). `unknown` khi không có kho (`null`) hoặc đọc hỏng (vd JSON hỏng) —
 * người gọi tự quyết nghĩa của "không biết"; hàm không bao giờ ném.
 */
export async function probeLoginHold(store: JournalStore | null): Promise<LoginHoldProbe> {
  if (!store) return "unknown";
  try {
    const record = await store.read();
    if (hasLiveLoginHold(record, Date.now())) return "held";
    if (record !== null && record.loginHoldId !== undefined) return "unresolved";
    return "free";
  } catch {
    return "unknown";
  }
}
