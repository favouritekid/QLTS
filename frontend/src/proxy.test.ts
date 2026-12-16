/**
 * Tests cho middleware `proxy` — trọng tâm: access token HẾT HẠN không còn tự
 * kết luận "hết phiên".
 *
 * Bối cảnh: `refresh_token` sống 30 ngày nhưng backend set `Path=/api`, nên
 * middleware (chạy trên `/dashboard`, `/admissions/...`) KHÔNG bao giờ nhận
 * được cookie đó — nó không có dữ liệu để kết luận phiên đã chết. Trước đây nó
 * vẫn xoá `access_token` và 307 về /login, biến mọi lần F5 / mở tab mới sau 15
 * phút thành một lần đăng nhập lại, kể cả khi client vừa cố ý giữ phiên qua
 * một refresh hỏng tạm thời.
 *
 * Chạy middleware THẬT với `NextRequest` thay vì tách một hàm thuần ra test:
 * quyết định nằm ở chính nhánh này, và một test trên hàm phụ sẽ vẫn xanh khi
 * nhánh trong middleware bị đổi.
 */
import { describe, it, expect, vi, afterEach } from "vitest";
import { NextRequest } from "next/server";

import { proxy } from "./proxy";

const BASE = "https://qlts.tnpc.edu.vn";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

/**
 * Máy chủ giả cho `GET /api/users/me` mà proxy hỏi ở `/login` (việc 1, lượt 1): trả 200 `{id}` — phiên sống. Ca nào cần proxy
 * hỏi máy chủ thì gọi hàm này; trả về spy để ca đếm số lần hỏi.
 */
function backendSaysAlive() {
  const fetchSpy = vi.fn(async () => ({
    status: 200,
    ok: true,
    headers: new Headers(),
    json: async () => ({ id: 25 }),
  }));
  vi.stubEnv("BACKEND_INTERNAL_URL", "http://backend:8000");
  vi.stubGlobal("fetch", fetchSpy);
  return fetchSpy;
}

/** JWT không ký (middleware chỉ decode payload, không verify chữ ký). */
function makeToken(payload: Record<string, unknown>): string {
  const b64 = (obj: unknown) =>
    Buffer.from(JSON.stringify(obj))
      .toString("base64")
      .replace(/\+/g, "-")
      .replace(/\//g, "_")
      .replace(/=+$/, "");
  return `${b64({ alg: "HS256", typ: "JWT" })}.${b64(payload)}.sig`;
}

function accessToken(expiresInSeconds: number, role = "officer") {
  return makeToken({
    sub: "officer1",
    user_id: 25,
    role,
    type: "access",
    // Việc 1, lượt 1: `/login` chỉ hỏi máy chủ khi token DÙNG ĐƯỢC (đúng loại, còn hạn, có `jti`) — thiếu `jti` thì proxy
    // hiện ô ngay mà không hỏi. Các nhánh khác của tệp này không đọc `jti`.
    jti: "jti-proxy-test",
    exp: Math.floor(Date.now() / 1000) + expiresInSeconds,
  });
}

function requestWith(token: string | undefined, path = "/admissions/611") {
  const req = new NextRequest(new URL(path, BASE));
  if (token) req.cookies.set("access_token", token);
  return req;
}

describe("proxy — access token hết hạn", () => {
  // Ca sự cố: officer rời máy hơn 15 phút rồi F5 (hoặc mở hồ sơ ở tab mới).
  it("hết hạn gần đây → sang /session-refresh kèm return-url", async () => {
    const res = await proxy(requestWith(accessToken(-120))); // hết hạn 2 phút trước

    expect(res.status).toBe(307);
    const location = res.headers.get("location") ?? "";
    expect(location).toContain("/session-refresh");
    expect(location).toContain("redirect=");
    expect(location).toContain("admissions");
  });

  // KHÔNG được `next()`: Server Component sẽ fetch ngay bằng token hết hạn →
  // 401 → server.ts redirect /login?force_login=true → nhánh force_login xoá
  // SẠCH cả refresh_token, mất phiên trước khi client kịp hydrate.
  it("hết hạn gần đây → KHÔNG cho request đi thẳng vào route SSR", async () => {
    const res = await proxy(requestWith(accessToken(-120)));

    expect(res.status).not.toBe(200);
    expect(res.headers.get("location") ?? "").not.toContain("/login");
  });

  it("hết hạn gần đây → KHÔNG xoá cookie nào (refresh_token là thứ cứu phiên)", async () => {
    const res = await proxy(requestWith(accessToken(-120)));

    const setCookie = res.headers.get("set-cookie") ?? "";
    expect(setCookie).not.toContain("access_token=;");
    expect(setCookie).not.toContain("refresh_token=;");
  });

  it("hết hạn cả tuần (refresh_token vẫn còn) → vẫn sang /session-refresh", async () => {
    const res = await proxy(requestWith(accessToken(-7 * 24 * 3600)));

    expect(res.status).toBe(307);
    expect(res.headers.get("location") ?? "").toContain("/session-refresh");
  });

  it("trang /session-refresh phải công khai (nếu không sẽ tự đá chính nó → vòng lặp)", async () => {
    const res = await proxy(new NextRequest(new URL("/session-refresh?redirect=/admissions/611", BASE)));

    expect(res.status).toBe(200);
    expect(res.headers.get("location")).toBeNull();
  });

  // Quá cửa sổ refresh_token (30 ngày) → không còn gì để cứu, đá về login luôn
  // thay vì cho user nhìn trang rỗng rồi mới bị đá.
  it("hết hạn quá 30 ngày → redirect /login kèm return-url", async () => {
    const res = await proxy(requestWith(accessToken(-31 * 24 * 3600)));

    expect(res.status).toBe(307);
    const location = res.headers.get("location") ?? "";
    expect(location).toContain("/login");
    expect(location).toContain("redirect=");
  });
});

describe("proxy — không có access cookie", () => {
  // "Không có cookie ⇒ chưa từng đăng nhập" là suy luận SAI với đúng những
  // người đang dùng hệ thống: mọi phiên tạo TRƯỚC khi cookie được nới tuổi thọ
  // vẫn mất cookie sau 15 phút (cả cơ sở người dùng, trong 30 ngày đầu sau
  // deploy), chưa kể eviction. `refresh_token` (Path=/api) có thể vẫn sống mà
  // middleware không nhìn thấy.
  it("không có access_token → sang /session-refresh kèm return-url", async () => {
    const res = await proxy(requestWith(undefined));

    expect(res.status).toBe(307);
    const location = res.headers.get("location") ?? "";
    expect(location).toContain("/session-refresh");
    expect(location).toContain("redirect=");
    expect(location).toContain("admissions");
  });

  it("không có access_token → KHÔNG xoá cookie nào", async () => {
    const res = await proxy(requestWith(undefined));

    const setCookie = res.headers.get("set-cookie") ?? "";
    expect(setCookie).not.toContain("refresh_token=;");
    expect(setCookie).not.toContain("access_token=;");
  });

  // Cùng một hàm dựng URL cho mọi nhánh, nên return-url ngoại lai bị loại ở
  // MỌI lối vào — không nhánh nào được quên `isValidRedirect`.
  it("return-url ngoại lai bị loại bỏ, không đính vào /session-refresh", async () => {
    const req = new NextRequest(new URL("/admissions/611", BASE));
    const res = await proxy(req);
    const location = res.headers.get("location") ?? "";

    expect(location).toContain("/session-refresh");
    expect(location).not.toContain("evil.com");
  });
});

describe("proxy — các nhánh KHÔNG được nới lỏng", () => {
  it("token sai định dạng → vẫn redirect /login", async () => {
    const res = await proxy(requestWith("khong-phai-jwt"));

    expect(res.status).toBe(307);
    expect(res.headers.get("location") ?? "").toContain("/login");
  });

  it("token còn hạn → đi tiếp bình thường", async () => {
    const res = await proxy(requestWith(accessToken(600)));

    expect(res.status).toBe(200);
    expect(res.headers.get("location")).toBeNull();
  });

  // RBAC vẫn chạy trên token còn hạn: đây là gate UX, backend Casbin là gate
  // thật, nhưng nới nhánh hết-hạn không được phép làm hỏng nhánh này.
  it("officer vào route admin → vẫn bị đẩy khỏi trang admin", async () => {
    const res = await proxy(requestWith(accessToken(600, "officer"), "/admin/users"));

    expect(res.status).toBe(307);
    expect(res.headers.get("location") ?? "").not.toContain("/admin/users");
  });

  // L3b bản 2 (Codex V1-1, F-L3b-5): `/admin` TRẦN — không có gạch chéo sau. Test cũ chỉ ghim `/admin/<con>`, nên đổi hàm chung
  // `isAdminRoute` sang `p === "/admin" || p.startsWith("/admin/")` vẫn xanh ở đây; ca này + bảng chân trị
  // (`lib/auth/route-access.test.ts`) ghim đúng hành vi hôm nay: cán bộ mở `/admin` ⇒ về `/dashboard`.
  it("F-L3b-5: officer mở /admin TRẦN → bị đẩy về /dashboard", async () => {
    const res = await proxy(requestWith(accessToken(600, "officer"), "/admin"));

    expect(res.status).toBe(307);
    expect(new URL(res.headers.get("location") ?? "", BASE).pathname).toBe("/dashboard");
  });

  // Nhánh hết-hạn nằm TRƯỚC bước RBAC, nên nếu nó `next()` thì một token hết
  // hạn sẽ vào thẳng vỏ trang admin mà không qua kiểm quyền.
  it("token HẾT HẠN vào route admin → không được vào vỏ trang admin", async () => {
    const res = await proxy(requestWith(accessToken(-120, "officer"), "/admin/users"));

    expect(res.status).toBe(307);
    expect(res.headers.get("location") ?? "").not.toContain("/admin/users");
  });
});

/**
 * Tên những cookie mà response ra lệnh XOÁ.
 *
 * Assert trên chuỗi `set-cookie` gộp rất dễ xanh oan: `not.toContain("refresh_token=;")`
 * vẫn xanh khi cookie bị xoá bằng `Max-Age=0` kèm một giá trị rác. Ở đây dựng
 * đúng danh sách rồi so bằng `toEqual`, nên xoá THỪA một cookie cũng đỏ — đó
 * mới là điều cần khoá ở `reauth`.
 */
function deletedCookieNames(res: Response): string[] {
  const headers = res.headers as Headers & { getSetCookie?: () => string[] };
  const raw =
    typeof headers.getSetCookie === "function"
      ? headers.getSetCookie()
      : (headers.get("set-cookie") ?? "").split(/,(?=[^;]+?=)/);

  return raw
    .map((c) => c.trim())
    .filter((c) => c !== "")
    .filter(
      (c) =>
        /^[^=]+=;/.test(c) ||
        /max-age=0/i.test(c) ||
        /expires=thu, 01 jan 1970/i.test(c),
    )
    .map((c) => c.split("=")[0].trim())
    .sort();
}

describe("proxy — /login?reauth=true đăng nhập lại mà KHÔNG bỏ phiên 30 ngày", () => {
  /** Phiên đầy đủ: cả ba cookie đều đang có mặt. */
  function loginRequest(query: string, token?: string) {
    const req = new NextRequest(new URL(`/login${query}`, BASE));
    if (token) req.cookies.set("access_token", token);
    req.cookies.set("refresh_token", "refresh-song-30-ngay");
    req.cookies.set("csrf_token", "gen-1");
    return req;
  }

  // Đảo chiều (việc 1, lượt 1, U15): trước đây `reauth` xoá đúng `access_token`. Nay lớp đầu web KHÔNG ghi cookie nào — kể cả
  // `access_token`: phản hồi xoá về muộn sẽ xoá luôn cookie của lần đăng nhập mới ở tab khác.
  it("U15: KHÔNG xoá cookie nào — giữ cả access_token, refresh_token, csrf_token", async () => {
    const res = await proxy(loginRequest("?reauth=true", accessToken(600)));

    expect(deletedCookieNames(res)).toEqual([]);
  });

  // Đây là lý do khối `reauth` phải nằm TRƯỚC nhánh `isAuthRoute`: nhánh đó
  // thấy token còn hạn là đẩy về dashboard, tức ném người dùng trở lại đúng
  // trang vừa từ chối họ.
  it("access token CÒN HẠN vẫn ở lại /login, không bị đẩy về dashboard", async () => {
    const res = await proxy(loginRequest("?reauth=true", accessToken(600)));

    expect(res.status).toBe(200);
    expect(res.headers.get("location")).toBeNull();
  });

  it("U15: access token đã HẾT HẠN cũng ở lại /login, không xoá cookie nào", async () => {
    const res = await proxy(loginRequest("?reauth=true", accessToken(-120)));

    expect(res.status).toBe(200);
    expect(deletedCookieNames(res)).toEqual([]);
  });

  it("không còn access cookie ⇒ vẫn vào được /login, không xoá gì thêm", async () => {
    const res = await proxy(loginRequest("?reauth=true"));

    expect(res.status).toBe(200);
    expect(deletedCookieNames(res)).not.toContain("refresh_token");
    expect(deletedCookieNames(res)).not.toContain("csrf_token");
  });

  // Đảo chiều (việc 1, lượt 1, U15; CHOT W4.2 #9b). Trước đây cùng có mặt thì cờ XOÁ SẠCH thắng. Nay proxy không xoá cookie
  // nào ở bất kỳ cờ nào, nên "thắng" chỉ còn là chọn ĐƯỜNG: `reauth` luôn hiện ô đăng nhập, không hỏi máy chủ — người tới đây là
  // vì tầng trên vừa bị từ chối, đẩy họ về trang chủ theo kết quả hỏi là ném họ lại đúng chỗ vừa hỏng.
  it("U15: đi kèm force_login ⇒ reauth THẮNG: không xoá, không hỏi máy chủ, hiện ô", async () => {
    const fetchSpy = backendSaysAlive();
    const res = await proxy(loginRequest("?reauth=true&force_login=true", accessToken(600)));

    expect(res.status).toBe(200);
    expect(res.headers.get("location")).toBeNull();
    expect(fetchSpy).not.toHaveBeenCalled();
    expect(deletedCookieNames(res)).toEqual([]);
  });

  // Việc 1, lượt 1: `/login` trần với token dùng được ⇒ proxy HỎI máy chủ; phiên sống ⇒ trang chủ của vai (Đ1).
  it("KHÔNG có reauth ⇒ hỏi máy chủ, phiên sống ⇒ về trang chủ của vai", async () => {
    backendSaysAlive();
    const res = await proxy(loginRequest("", accessToken(600, "officer")));

    expect(res.status).toBe(307);
    expect(res.headers.get("location") ?? "").toContain("/dashboard/officer");
  });

  // `/register` cũng là auth route, nên dùng `isAuthRoute` làm điều kiện sẽ
  // cho `/register?reauth=true` vừa xoá cookie vừa vượt qua nhánh
  // đẩy-về-dashboard — người đang đăng nhập bị đưa thẳng vào màn đăng ký.
  it("/register?reauth=true KHÔNG được hưởng nhánh reauth", async () => {
    const req = new NextRequest(new URL("/register?reauth=true", BASE));
    req.cookies.set("access_token", accessToken(600, "officer"));
    req.cookies.set("refresh_token", "refresh-song-30-ngay");
    req.cookies.set("csrf_token", "gen-1");
    const res = await proxy(req);

    expect(deletedCookieNames(res)).toEqual([]);
    expect(res.status).toBe(307);
    expect(res.headers.get("location") ?? "").toContain("/dashboard/officer");
  });

  // Cờ này chỉ có nghĩa ở trang login. Trên route được bảo vệ nó không được
  // biến thành một cách xoá cookie của người khác qua link.
  it("reauth trên route được bảo vệ KHÔNG xoá cookie nào", async () => {
    const req = new NextRequest(new URL("/admissions/611?reauth=true", BASE));
    req.cookies.set("access_token", accessToken(-120));
    const res = await proxy(req);

    expect(deletedCookieNames(res)).toEqual([]);
    expect(res.headers.get("location") ?? "").toContain("/session-refresh");
  });
});
