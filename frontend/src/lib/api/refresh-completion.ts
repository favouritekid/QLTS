// src/lib/api/refresh-completion.ts
/**
 * Tín hiệu "một lần làm mới phiên vừa HOÀN TẤT" (gói socket sau đăng nhập,
 * 11-12-2026, kế hoạch bản 3 — B3).
 *
 * Người nghe hiện nay: phần tự lành bắt tay của socket (`lib/socket/client.ts`).
 * Một socket bị máy chủ TỪ CHỐI bắt tay chỉ được thử lại lần nữa khi có bằng
 * chứng đã có token mới — chính là tín hiệu này.
 *
 * 🔑 CHỈ MỘT chỗ phát: cuối `runAsLeader` trong `refresh.ts`, SAU mọi cổng
 * (kỷ nguyên đăng nhập đổi giữa chừng ⇒ bỏ; ghi nhật ký hỏng ⇒ bỏ; kết quả
 * không phải `success` ⇒ bỏ). KHÔNG phát ở:
 *  - nhánh dùng lại bằng chứng của tab khác trong `doRefresh` (`cleared` còn
 *    tươi; `blocked` với bản ghi `success`) — tab này không POST gì;
 *  - `followOtherTab` — tab kia tự phát, các tab còn lại nhận qua `storage`;
 *  - đăng nhập (`login-exchange.ts`);
 *  - chỗ ghi mốc throttle trong `runAsLeader` — mốc ấy được ghi TRƯỚC khi ghi
 *    kết quả vào nhật ký, nên một lần làm mới còn có thể hỏng sau đó.
 *
 * Mỗi thông báo mang:
 *  - `id` ngẫu nhiên — người nghe cấp tối đa MỘT lượt cho mỗi `id` (cùng một
 *    thông báo có thể tới hai lần: trong tab và qua `storage`);
 *  - kỷ nguyên đăng nhập lúc phát — người nghe ở tab khác bỏ thông báo của
 *    một phiên khác.
 *
 * Storage bị chặn (quota / private mode) ⇒ chỉ mất tín hiệu LIÊN TAB; người nghe
 * trong chính tab vẫn nhận (NỢ-SK-5).
 *
 * Module chỉ import `session-flags` (không import `refresh.ts`, không import
 * `client.ts`) để không tạo vòng import.
 */
import { readLoginEpochState } from "./session-flags";

/** Khoá `localStorage` mang thông báo sang tab khác. */
export const REFRESH_COMPLETED_KEY = "qlts_refresh_completed";

export interface RefreshCompletion {
  /** Ngẫu nhiên, mỗi lần làm mới thành công một giá trị. */
  readonly id: string;
  /** Kỷ nguyên đăng nhập lúc phát; `null` = không biết (storage chặn / mất). */
  readonly epoch: string | null;
  /** `Date.now()` lúc phát — chỉ để chẩn đoán, không ai ra quyết định theo nó. */
  readonly at: number;
  /** `true` = phát trong CHÍNH tab này; `false` = nhận từ tab khác qua `storage`. */
  readonly local: boolean;
}

export type RefreshCompletionListener = (completion: RefreshCompletion) => void;

const listeners = new Set<RefreshCompletionListener>();
let latest: RefreshCompletion | null = null;
let storageListenerInstalled = false;

function newCompletionId(): string {
  const c = globalThis.crypto;
  if (c && typeof c.randomUUID === "function") return c.randomUUID();
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
}

function currentEpoch(): string | null {
  const state = readLoginEpochState();
  return state.known ? state.epoch : null;
}

function notify(completion: RefreshCompletion): void {
  // Chép ra mảng: người nghe có thể tự gỡ mình ngay trong lúc được gọi.
  for (const listener of Array.from(listeners)) {
    try {
      listener(completion);
    } catch {
      // Một người nghe hỏng không được làm hỏng lần làm mới đã thành công,
      // cũng không được chặn người nghe khác.
    }
  }
}

/**
 * Đọc giá trị của khoá `qlts_refresh_completed`. Rác / thiếu trường ⇒ `null`
 * (không phải thông báo).
 */
export function parseRefreshCompletion(
  raw: string | null,
): Omit<RefreshCompletion, "local"> | null {
  if (raw === null) return null;
  try {
    const value = JSON.parse(raw) as { i?: unknown; e?: unknown; t?: unknown } | null;
    if (!value || typeof value.i !== "string" || value.i.length === 0) return null;
    const epoch = typeof value.e === "string" && value.e.length > 0 ? value.e : null;
    const at = typeof value.t === "number" && Number.isFinite(value.t) ? value.t : 0;
    return { id: value.i, epoch, at };
  } catch {
    return null;
  }
}

/** Sự kiện `storage` do TAB KHÁC ghi khoá thông báo. */
export function handleRefreshCompletionStorageEvent(event: StorageEvent): void {
  if (event.key === "qlts_last_refresh_at" && event.newValue) {
    const fromMark: RefreshCompletion = {
      id: `moc-${event.newValue}`,
      epoch: currentEpoch(),
      at: Number(event.newValue),
      local: false,
    };
    latest = fromMark;
    notify(fromMark);
    return;
  }
  if (event.key !== REFRESH_COMPLETED_KEY) return;
  const parsed = parseRefreshCompletion(event.newValue);
  if (!parsed) return;
  const completion: RefreshCompletion = { ...parsed, local: false };
  latest = completion;
  notify(completion);
}

function ensureStorageListener(): void {
  if (storageListenerInstalled || typeof window === "undefined") return;
  window.addEventListener("storage", handleRefreshCompletionStorageEvent);
  storageListenerInstalled = true;
}

/**
 * Phát thông báo "làm mới hoàn tất". 🔑 Chỉ `runAsLeader` (`refresh.ts`) được
 * gọi, ở dòng cuối, sau mọi cổng. Không bao giờ ném.
 */
export function publishRefreshCompleted(): void {
  try {
    const completion: RefreshCompletion = {
      id: newCompletionId(),
      epoch: currentEpoch(),
      at: Date.now(),
      local: true,
    };
    latest = completion;
    if (typeof window !== "undefined") {
      try {
        window.localStorage.setItem(
          REFRESH_COMPLETED_KEY,
          JSON.stringify({ i: completion.id, e: completion.epoch, t: completion.at }),
        );
      } catch {
        // NỢ-SK-5: storage chặn ⇒ tab khác không nhận; tab này vẫn nhận bên dưới.
      }
    }
    notify(completion);
  } catch {
    // Không bao giờ làm hỏng một lần làm mới đã thành công.
  }
}

/** Thông báo gần nhất tab này biết (phát trong tab hoặc nhận qua `storage`). */
export function latestRefreshCompletion(): RefreshCompletion | null {
  return latest;
}

/** `id` của thông báo gần nhất; `null` = chưa có thông báo nào. */
export function latestCompletedId(): string | null {
  return latest?.id ?? null;
}

/** Đăng ký người nghe; trả hàm gỡ. Lần đăng ký đầu cài luôn người nghe `storage`. */
export function subscribeRefreshCompleted(listener: RefreshCompletionListener): () => void {
  ensureStorageListener();
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}
