/**
 * Ca V2 (nợ việc 1, gói V) — lỗi do cổng `safe-api` ném ra KHÔNG mang thông điệp gốc.
 *
 * Vì sao có ca này: khi một lời gọi `APIRequestContext` hỏng, Playwright ném lỗi mà thông điệp kèm khối "Call log" in
 * NGUYÊN header của yêu cầu — kể cả `cookie:`. Log CI của kho này là CÔNG KHAI. Mọi lời gọi HTTP có cookie của suite
 * `session` đi qua `guardedCall` (`src/test/e2e/helpers/safe-api-core.ts`), và hợp đồng của nó là: lỗi ném ra chỉ có
 * NHÃN bước + TÊN LỚP của lỗi gốc — không `message`, không `stack`, không `cause` của lỗi gốc.
 *
 * Giá trị trong ca là CHUỖI GIẢ (`CANARY-…`), không phải cookie / token thật nào.
 *
 * Vì sao tệp này nằm ngoài `src/test/e2e/`: `vitest.config` loại trừ thư mục ấy khỏi việc TÌM test (spec Playwright
 * không chạy được dưới vitest), nên một canary đặt trong đó sẽ KHÔNG bao giờ chạy — cùng lý do và cùng khuôn với
 * `log-redaction.test.ts`. Mô-đun được nạp là LÕI THUẦN (`safe-api-core.ts`): nó không import `@playwright/test`.
 *
 * Không phủ được ở đây: việc MỌI lời gọi trong `safe-api.ts` đều đi qua `guardedCall` (cần Playwright thật). Phần ấy do
 * khoá tĩnh Tier 5 (`TestKhoaSafeApiSpecPhien`: spec không tự chạm bề mặt yêu cầu) và phép đo thật trên CI
 * (nhánh `ci/nov1-v0a-r5`: lời gọi qua `safe-api.ts` in 0 lần `CANARY-`) canh.
 */
import { describe, expect, it } from "vitest";

import {
  SafeApiError,
  describeErrorClass,
  guardedCall,
  hideApiError,
} from "./e2e/helpers/safe-api-core";

/** Giá trị cookie GIẢ — nếu nó xuất hiện ở đầu ra của lỗi đã giấu thì hợp đồng đã vỡ. */
const CANARY = "CANARY-0123456789abcdef";

/** Hình lỗi của Playwright khi lời gọi hỏng: thông điệp kèm "Call log" in header `cookie:`. */
function playwrightLikeError(): Error {
  const error = new Error(
    `apiRequestContext.get: connect ECONNREFUSED 127.0.0.1:1\nCall log:\n  - → GET http://127.0.0.1:1/api/x\n` +
      `    - user-agent: Playwright\n    - cookie: refresh_token=${CANARY}\n`
  );
  error.name = "Error";
  return error;
}

/** Mọi nơi một lỗi có thể in nội dung: message, stack, chuỗi hoá, các thuộc tính riêng. */
function everythingPrintable(error: unknown): string {
  const e = error as Error;
  return [
    String(e.message),
    String(e.stack),
    String(error),
    JSON.stringify(error, Object.getOwnPropertyNames(error as object)),
  ].join("\n");
}

async function thrownBy(run: () => Promise<unknown>): Promise<unknown> {
  try {
    await guardedCall("bước thử", run);
  } catch (error) {
    return error;
  }
  throw new Error("lỗi DỰNG: guardedCall không ném lỗi");
}

describe("safe-api-core — lỗi đã giấu không mang thông điệp gốc (V2)", () => {
  it("đối chứng dương: lỗi gốc KHÔNG đã giấu CÓ mang canary ở message, stack và chuỗi hoá (phép đo không mù)", () => {
    const original = playwrightLikeError();

    expect(original.message).toContain(CANARY);
    expect(original.message).toContain("cookie:");
    expect(everythingPrintable(original)).toContain(CANARY);
  });

  const SHAPES: Record<string, () => unknown> = {
    "Error có Call log": () => playwrightLikeError(),
    "Error có cause mang canary": () => {
      const error = new Error("lỗi ngoài", { cause: playwrightLikeError() });
      return error;
    },
    "chuỗi ném thẳng": () => `connect ECONNREFUSED cookie: refresh_token=${CANARY}`,
    "đối tượng thường có message": () => ({ message: `cookie: refresh_token=${CANARY}`, stack: CANARY }),
  };

  it.each(Object.keys(SHAPES))("V2 — %s ⇒ SafeApiError, không một ký tự canary / cookie / Call log", async (shape) => {
    const thrown = await thrownBy(async () => {
      throw SHAPES[shape]();
    });

    expect(thrown).toBeInstanceOf(SafeApiError);
    const printable = everythingPrintable(thrown);
    expect(printable).not.toContain(CANARY);
    expect(printable).not.toContain("cookie:");
    expect(printable).not.toContain("Call log");
  });

  it("lỗi ném ra KHÔNG có `cause` (reporter in cả chuỗi cause)", async () => {
    const thrown = await thrownBy(async () => {
      throw new Error("lỗi ngoài", { cause: playwrightLikeError() });
    });

    expect("cause" in (thrown as object)).toBe(false);
  });

  it("lỗi ném ra mang đúng NHÃN bước và TÊN LỚP của lỗi gốc", async () => {
    const thrown = (await thrownBy(async () => {
      throw new TypeError("không in câu này");
    })) as SafeApiError;

    expect([thrown.step, thrown.errorClass]).toEqual(["bước thử", "TypeError"]);
    expect(thrown.message).toContain("bước thử");
    expect(thrown.message).toContain("TypeError");
    expect(thrown.message).not.toContain("không in câu này");
  });

  it("lỗi ĐỒNG BỘ ném ngay trong hàm chạy cũng bị giấu", async () => {
    const thrown = await thrownBy(() => {
      throw playwrightLikeError();
    });

    expect(thrown).toBeInstanceOf(SafeApiError);
    expect(everythingPrintable(thrown)).not.toContain(CANARY);
  });

  it("tên lớp lỗi lạ (không phải định danh ngắn) ⇒ 'Error', không in chuỗi tuỳ ý của lỗi gốc", () => {
    const hostile = new Error("x");
    hostile.name = `cookie: refresh_token=${CANARY}`;

    expect(describeErrorClass(hostile)).toBe("Error");
    expect(everythingPrintable(hideApiError("bước thử", hostile))).not.toContain(CANARY);
  });

  it("giá trị ném không phải Error ⇒ tên kiểu (`typeof`), không phải nội dung", () => {
    expect([describeErrorClass(`cookie: ${CANARY}`), describeErrorClass(undefined), describeErrorClass(null)]).toEqual([
      "string",
      "undefined",
      "object",
    ]);
  });

  it("lỗi đã giấu đi qua một lớp bọc nữa vẫn là CHÍNH lỗi ấy (không lồng thêm nhãn)", () => {
    const once = hideApiError("bước một", playwrightLikeError());

    expect(hideApiError("bước hai", once)).toBe(once);
  });

  it("đối chứng dương của hàm bọc: không lỗi ⇒ trả đúng giá trị", async () => {
    await expect(guardedCall("bước thử", async () => 42)).resolves.toBe(42);
  });
});
