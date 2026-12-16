/**
 * Lõi THUẦN của `safe-api.ts`: GIẤU lỗi gốc của một lời gọi HTTP có mang cookie.
 *
 * Vì sao có lõi này: khi một lời gọi `APIRequestContext` hỏng (mạng, hết giờ, cổng đóng), Playwright
 * ném lỗi mà thông điệp kèm khối "Call log" — khối ấy in NGUYÊN các header của yêu cầu, kể cả
 * `cookie:` do hũ gắn. Reporter `list` của CI in thông điệp ấy ra log Actions, mà kho này PUBLIC
 * (log ai cũng đọc được). Giá trị cookie là token phiên thật của tài khoản CI ⇒ rò.
 *
 * Cách chặn: mọi lời gọi HTTP có cookie của suite `session` đi qua `guardedCall`. Nó bắt lỗi gốc và
 * ném một lỗi MỚI chỉ mang NHÃN bước + TÊN LỚP của lỗi gốc. Lỗi mới KHÔNG có `message` gốc, KHÔNG có
 * `cause` (reporter in cả chuỗi `cause`), và stack của nó sinh ra tại đây (không mang thông điệp gốc).
 *
 * TÊN LỚP cũng là chuỗi do lỗi gốc cung cấp (`error.name` gán được tuỳ ý) nên KHÔNG được in nguyên: chỉ tên nằm trong
 * DANH SÁCH CHO PHÉP tường minh (`ERROR_CLASS_ALLOWLIST`, so khớp CHÍNH XÁC) mới được in, mọi tên khác ⇒ `"Error"`. Bản đầu
 * kiểm theo DẠNG (định danh ngắn) — dạng không phải bằng chứng: `name = "CANARY123"` có dạng định danh hợp lệ và lọt ra log
 * (Codex lượt 1, K1).
 *
 * Vì sao tách khỏi `safe-api.ts`: tệp ấy phải `import` giá trị của `@playwright/test`
 * (`request`, qua `e2e-fixtures`); vitest loại trừ `src/test/e2e/**` khỏi việc TÌM test, nhưng một
 * tệp test đặt ngoài thư mục ấy vẫn nạp được mô-đun này nếu nó KHÔNG import Playwright — cùng khuôn
 * `log-redaction.ts` (xem `src/test/log-redaction.test.ts`). Ca V2
 * (`src/test/safe-api-core.test.ts`) khoá hợp đồng "lỗi ném ra không chứa thông điệp gốc".
 *
 * KHÔNG import `@playwright/test` ở đây — dù chỉ một giá trị — nếu không ca V2 không nạp được.
 */

/**
 * Tên lớp lỗi ĐƯỢC PHÉP in — so khớp CHÍNH XÁC (phân biệt hoa thường, không tiền tố). Mọi tên khác ⇒ `"Error"`.
 * Mỗi tên là một hằng của JS / Playwright / Node, không mang dữ liệu thay đổi của lời gọi:
 *  - `Error`: lỗi mặc định của Node và Playwright khi mạng hỏng (`connect ECONNREFUSED`, cổng đóng).
 *  - `TypeError`: `fetch failed` của undici, đối số sai, gọi hàm đã tách khỏi `this`.
 *  - `RangeError`: giá trị số / độ dài ngoài miền (thời hạn, kích thước bộ đệm).
 *  - `ReferenceError`, `SyntaxError`: lỗi của chính mã chạy trong lời gọi (`SyntaxError` còn là lỗi `JSON.parse` của thân phản hồi).
 *  - `EvalError`, `URIError`, `AggregateError`: lớp lỗi chuẩn còn lại của ECMAScript (`URIError`: `decodeURIComponent` hỏng).
 *  - `TimeoutError`: Playwright ném khi lời gọi hết hạn (`Timeout 30000ms exceeded`).
 *  - `AbortError`: Node / trình duyệt ném khi lời gọi bị huỷ (`AbortSignal`).
 * Thêm một tên mới ⇒ thêm vào đây VÀ vào danh sách đối chứng dương ở `src/test/safe-api-core.test.ts`.
 */
const ERROR_CLASS_ALLOWLIST: ReadonlySet<string> = new Set([
  "Error",
  "TypeError",
  "RangeError",
  "ReferenceError",
  "SyntaxError",
  "EvalError",
  "URIError",
  "AggregateError",
  "TimeoutError",
  "AbortError",
]);

/** Lỗi của một lời gọi API đã bị GIẤU lỗi gốc. Chỉ có nhãn bước và tên lớp lỗi gốc. */
export class SafeApiError extends Error {
  readonly step: string;
  readonly errorClass: string;

  constructor(step: string, errorClass: string) {
    // Không truyền `{ cause }`: reporter của Playwright in cả chuỗi `cause`.
    super(`${step}: lời gọi API thất bại (${errorClass}) — đã giấu lỗi gốc`);
    this.name = "SafeApiError";
    this.step = step;
    this.errorClass = errorClass;
  }
}

/**
 * Tên lớp của lỗi gốc, an toàn để in. KHÔNG bao giờ đọc `message` / `stack` / `cause`.
 * `Error` có tên NGOÀI `ERROR_CLASS_ALLOWLIST` (kể cả tên dạng định danh) ⇒ `"Error"`.
 * Giá trị không phải `Error` ⇒ `typeof` của nó (một chuỗi ném thẳng có thể mang cookie).
 */
export function describeErrorClass(error: unknown): string {
  if (error instanceof Error) {
    return ERROR_CLASS_ALLOWLIST.has(error.name) ? error.name : "Error";
  }
  return typeof error;
}

/** Dựng lỗi đã giấu cho `step` từ lỗi gốc `original` (lỗi gốc chỉ được nhìn bằng `describeErrorClass`). */
export function hideApiError(step: string, original: unknown): SafeApiError {
  if (original instanceof SafeApiError) return original;
  return new SafeApiError(step, describeErrorClass(original));
}

/**
 * Chạy `run` (MỘT lời gọi HTTP có thể mang cookie). Lỗi ⇒ ném `SafeApiError` thay cho lỗi gốc.
 * Lỗi ĐỒNG BỘ ném ngay trong `run` cũng bị bắt (nằm trong `try`).
 */
export async function guardedCall<T>(step: string, run: () => Promise<T>): Promise<T> {
  try {
    return await run();
  } catch (error) {
    throw hideApiError(step, error);
  }
}
