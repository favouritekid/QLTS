/**
 * PHÉP ĐO R5 (nợ việc 1, gói V, lượt 1) — CHỈ ở nhánh `ci/nov1-v0a-r5`, KHÔNG BAO GIỜ gộp vào main.
 *
 * Câu hỏi đo (CX-1): khi một lời gọi `APIRequestContext` MANG COOKIE hỏng ở tầng mạng, thông điệp lỗi của
 * Playwright ("Call log") có in cookie ra log CI không — và cổng `safe-api.ts` (`guardedCall`) có chặn được không?
 *
 * Chỉ dùng chuỗi GIẢ có tiền tố `CANARY-` (kho PUBLIC; không đăng nhập, không đọc biến môi trường thật). Mỗi ca
 * mang MỘT nhãn riêng để đếm riêng trong log:
 *
 *   CANARY-HDR-…      lời gọi TRẦN, cookie đặt tay qua `headers: { Cookie }`   (đối chứng DƯƠNG — kỳ vọng > 0)
 *   CANARY-JAR-…      lời gọi TRẦN, cookie nằm trong hũ (`storageState`)       (K1b — đo, chưa biết trước)
 *   CANARY-WRAPHDR-…  như HDR nhưng đi qua `safeGet` của `safe-api.ts`         (kỳ vọng = 0)
 *   CANARY-WRAPJAR-…  như JAR nhưng đi qua `safeGet` của `safe-api.ts`         (kỳ vọng = 0)
 *
 * Mỗi ca ĐỎ CÓ CHỦ Ý (ném lại lỗi) để reporter `list` đưa đúng thứ lỗi ấy ra log Actions — đó là thứ cần đếm. In
 * thêm một dòng `R5-COUNT …` chỉ chứa SỐ ĐẾM (không chứa cookie).
 */
import { randomBytes } from "node:crypto";
import { createServer, type IncomingMessage, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { request as playwrightRequest, test, expect, type APIRequestContext } from "@playwright/test";

import type { Principal } from "./helpers/e2e-fixtures";
import { safeGet } from "./helpers/safe-api";

const CANARY_PREFIX = "refresh_token=CANARY-";

function canary(tag: string): string {
  return `CANARY-${tag}-${randomBytes(16).toString("hex")}`;
}

function listen(server: Server): Promise<number> {
  return new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => resolve((server.address() as AddressInfo).port));
  });
}

function close(server: Server): Promise<void> {
  return new Promise((resolve) => {
    server.close(() => resolve());
  });
}

/** Cổng loopback ĐÓNG: mở một máy chủ ở cổng 0, đọc cổng, đóng lại ⇒ kết nối tới đó bị từ chối (ECONNREFUSED). */
async function closedPort(): Promise<number> {
  const server = createServer();
  const port = await listen(server);
  await close(server);
  return port;
}

function countOf(haystack: string, needle: string): number {
  return haystack.split(needle).length - 1;
}

/** Hũ RIÊNG, rỗng, không header chung — đúng cách `safe-api.ts` dựng hũ thử. */
function emptyContext(): Promise<APIRequestContext> {
  return playwrightRequest.newContext({ storageState: { cookies: [], origins: [] }, extraHTTPHeaders: {} });
}

/** Hũ RIÊNG chỉ mang MỘT cookie GIẢ (kênh "hũ", K1b). */
function jarContext(value: string): Promise<APIRequestContext> {
  return playwrightRequest.newContext({
    storageState: {
      cookies: [
        {
          name: "refresh_token",
          value,
          domain: "127.0.0.1",
          path: "/",
          expires: -1,
          httpOnly: true,
          secure: false,
          sameSite: "Lax",
        },
      ],
      origins: [],
    },
    extraHTTPHeaders: {},
  });
}

/** Principal GIẢ chỉ để đưa một `APIRequestContext` tự dựng vào `safeGet` (hàm thật của `safe-api.ts`). */
function asSource(ctx: APIRequestContext): Principal {
  return { ctx } as unknown as Principal;
}

function report(caseName: string, error: unknown, tag: string): void {
  const text = error instanceof Error ? `${error.name}\n${error.message}\n${error.stack ?? ""}` : String(error);
  // Chỉ SỐ ĐẾM — không in chuỗi lỗi, không in cookie.
  console.log(
    `R5-COUNT case=${caseName} errorClass=${error instanceof Error ? error.name : typeof error} ` +
      `cookie_colon=${countOf(text.toLowerCase(), "cookie:")} canary=${countOf(text, `CANARY-${tag}-`)} ` +
      `anyCanary=${countOf(text, "CANARY-")}`
  );
}

test.describe("R5 — probe cookie trong lỗi mạng", () => {
  // `mode: "serial"` sẽ BỎ QUA các ca sau ca đỏ đầu tiên; `retries: 0` để mỗi ca in ĐÚNG một lần (CI mặc định retries 2).
  test.describe.configure({ mode: "default", retries: 0, timeout: 60_000 });

  test("R5-A — hũ rỗng ĐỘC LẬP: không cookie nào chảy vào, cookie đặt tay chỉ là cookie đặt tay", async () => {
    const seen: { names: string[]; cookie: string | null }[] = [];
    const server = createServer((req: IncomingMessage, res) => {
      seen.push({ names: Object.keys(req.headers).sort(), cookie: (req.headers.cookie as string | undefined) ?? null });
      res.statusCode = 204;
      res.end();
    });
    const port = await listen(server);
    const ctx = await emptyContext();
    try {
      const jarCount = (await ctx.storageState()).cookies.length;
      const url = `http://127.0.0.1:${port}/probe`;
      // (1) Không đặt cookie nào ⇒ máy nghe KHÔNG được thấy header `cookie`.
      await ctx.get(url);
      // (2) Đặt tay MỘT cookie GIẢ ⇒ máy nghe thấy đúng nó (so SÁNH trong bộ nhớ, không in).
      const value = canary("IND");
      await ctx.get(url, { headers: { Cookie: `refresh_token=${value}` } });
      const startsRight = seen[1]?.cookie?.startsWith(CANARY_PREFIX) ?? false;
      console.log(
        `R5-A jarCookies=${jarCount} requests=${seen.length} ` +
          `req1HasCookieHeader=${seen[0]?.cookie !== null} req2CookieStartsCanary=${startsRight} ` +
          `req1HeaderNames=${JSON.stringify(seen[0]?.names)} req2HeaderNames=${JSON.stringify(seen[1]?.names)}`
      );
      expect(jarCount, "hũ rỗng không được mang cookie nào").toBe(0);
      expect(seen.length).toBe(2);
      expect(seen[0]?.cookie, "request 1 (không đặt cookie) KHÔNG được mang header cookie").toBeNull();
      expect(startsRight, "request 2 mang đúng cookie đặt tay").toBe(true);
    } finally {
      await ctx.dispose();
      await close(server);
    }
  });

  test("R5-B1 — đối chứng DƯƠNG: lời gọi TRẦN, cookie đặt tay ở header, cổng đóng (ĐỎ CÓ CHỦ Ý)", async () => {
    const port = await closedPort();
    const ctx = await emptyContext();
    try {
      await ctx.get(`http://127.0.0.1:${port}/api/auth/refresh`, {
        headers: { Cookie: `refresh_token=${canary("HDR")}` },
        timeout: 10_000,
      });
      throw new Error("R5-B1: lời gọi tới cổng ĐÓNG lại thành công — phép đo mù");
    } catch (error) {
      report("HDR-trần", error, "HDR");
      throw error;
    } finally {
      await ctx.dispose();
    }
  });

  test("R5-B2 — K1b: lời gọi TRẦN, cookie nằm trong hũ, cổng đóng (ĐỎ CÓ CHỦ Ý)", async () => {
    const port = await closedPort();
    const ctx = await jarContext(canary("JAR"));
    try {
      await ctx.get(`http://127.0.0.1:${port}/api/auth/refresh`, { timeout: 10_000 });
      throw new Error("R5-B2: lời gọi tới cổng ĐÓNG lại thành công — phép đo mù");
    } catch (error) {
      report("JAR-trần", error, "JAR");
      throw error;
    } finally {
      await ctx.dispose();
    }
  });

  test("R5-B3 — đối chứng ĐÃ BỌC: như B1 nhưng qua safeGet của safe-api.ts (ĐỎ CÓ CHỦ Ý)", async () => {
    const port = await closedPort();
    const ctx = await emptyContext();
    try {
      await safeGet(asSource(ctx), `http://127.0.0.1:${port}/api/auth/refresh`, "R5-B3: GET qua cổng", {
        headers: { Cookie: `refresh_token=${canary("WRAPHDR")}` },
        timeout: 10_000,
      });
      throw new Error("R5-B3: lời gọi tới cổng ĐÓNG lại thành công — phép đo mù");
    } catch (error) {
      report("HDR-bọc", error, "WRAPHDR");
      throw error;
    } finally {
      await ctx.dispose();
    }
  });

  test("R5-B4 — đối chứng ĐÃ BỌC: như B2 (cookie trong hũ) nhưng qua safeGet (ĐỎ CÓ CHỦ Ý)", async () => {
    const port = await closedPort();
    const ctx = await jarContext(canary("WRAPJAR"));
    try {
      await safeGet(asSource(ctx), `http://127.0.0.1:${port}/api/auth/refresh`, "R5-B4: GET qua cổng", {
        timeout: 10_000,
      });
      throw new Error("R5-B4: lời gọi tới cổng ĐÓNG lại thành công — phép đo mù");
    } catch (error) {
      report("JAR-bọc", error, "WRAPJAR");
      throw error;
    } finally {
      await ctx.dispose();
    }
  });
});
