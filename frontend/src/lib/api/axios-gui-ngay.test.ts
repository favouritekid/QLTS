// src/lib/api/axios-gui-ngay.test.ts
/**
 * Khoá — request của phần mềm được GỬI NGAY, axios không chèn thêm lần chờ nào.
 *
 * Từ 1.21, adapter XHR của axios đọc cookie `XSRF-TOKEN` bằng `cookieStore.get()` (bất đồng bộ) rồi mới `send()`, khi trang và API
 * CÙNG tên miền và trình duyệt có `cookieStore`. Production đúng cả hai điều kiện; máy dev (khác cổng) và jsdom (không có
 * `cookieStore`) thì không ⇒ mọi bộ thử khác xanh mà production vẫn đổi hành vi. Hai chỗ dựa vào "gửi ngay":
 *  - `refresh.ts`: chốt R16 là `await` CUỐI CÙNG trước `axios.post`; thêm một lần chờ là thu hồi lọt qua chốt;
 *  - `client.ts`: dấu thế hệ phiên / kỷ nguyên đăng nhập đóng ở interceptor phải là dấu của lúc GỬI.
 *
 * Tệp này dựng lại đúng điều kiện production (cùng tên miền + `cookieStore` giả) và dùng axios THẬT, chỉ giả `XMLHttpRequest`.
 *  - Đối chứng: axios mặc định CÓ đọc `cookieStore` ⇒ bộ giả chạm đúng cơ chế. Đỏ ở đây nghĩa là axios đã đổi cơ chế: xem lại cả tệp.
 *  - Ba lối gửi của phần mềm: 0 lần đọc, vẫn gửi đủ.
 *  - Khoá tĩnh: lối gọi axios trực tiếp mới phải khai `withXSRFToken: false` và ghi vào danh sách dưới.
 */
import fs from "node:fs";
import path from "node:path";

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/config/env", async (importActual) => {
  const actual = await importActual<typeof import("@/lib/config/env")>();
  return { ...actual, env: { ...actual.env, NEXT_PUBLIC_API_URL: window.location.origin } };
});

import axios from "axios";

import { fetchSessionUserDirect } from "@/lib/auth/session-identity";
import { api } from "./client";
import { refreshAccessToken } from "./refresh";
import { installFakeIdb } from "./refresh-coordination/test-harness";
import { setApiLoggedOut } from "./session-flags";

/** Mảng thường, không `vi.fn`: cấu hình vitest bật `mockReset` nên thân `vi.fn` bị xoá giữa ca. */
let cookieReads: string[] = [];
let sentUrls: string[] = [];

class FakeXhr {
  status = 200;
  statusText = "OK";
  readyState = 4;
  timeout = 0;
  withCredentials = false;
  responseType = "";
  responseText = "{}";
  response = "{}";
  responseURL = "";
  onloadend: (() => void) | null = null;
  onabort: (() => void) | null = null;
  onerror: (() => void) | null = null;
  ontimeout: (() => void) | null = null;
  private url = "";

  open(_method: string, url: string) {
    this.url = url;
  }
  setRequestHeader() {}
  getAllResponseHeaders() {
    return "content-type: application/json\r\n";
  }
  addEventListener() {}
  removeEventListener() {}
  abort() {}
  send() {
    sentUrls.push(this.url);
    setTimeout(() => this.onloadend?.(), 0);
  }
}

beforeEach(() => {
  cookieReads = [];
  sentUrls = [];
  window.localStorage.clear();
  setApiLoggedOut(false);
  vi.stubGlobal("XMLHttpRequest", FakeXhr);
  Object.defineProperty(window, "cookieStore", {
    configurable: true,
    value: {
      get: async (name: string) => {
        cookieReads.push(name);
        return null;
      },
    },
  });
});

afterEach(() => {
  Reflect.deleteProperty(window, "cookieStore");
  vi.unstubAllGlobals();
});

describe("điều kiện như production: cùng tên miền, trình duyệt có cookieStore", () => {
  it("đối chứng: axios mặc định đọc cookieStore trước khi gửi", async () => {
    await axios.get(`${window.location.origin}/doi-chung`);

    expect(sentUrls).toEqual([`${window.location.origin}/doi-chung`]);
    expect(cookieReads).toEqual(["XSRF-TOKEN"]);
  });

  it("`api`: gửi, không đọc cookieStore", async () => {
    await api.get("/api/thu");

    expect(sentUrls).toEqual([`${window.location.origin}/api/thu`]);
    expect(cookieReads).toEqual([]);
  });

  it("làm mới phiên: gửi, không đọc cookieStore", async () => {
    installFakeIdb();
    document.cookie = "csrf_token=gen-cu; path=/";

    // Máy chủ giả không cấp cookie mới ⇒ kết quả là "không có bằng chứng" và hàm ném; ở đây chỉ đo lúc GỬI.
    await refreshAccessToken().catch(() => undefined);

    expect(sentUrls).toHaveLength(1);
    expect(sentUrls[0]).toContain("/auth/refresh");
    expect(cookieReads).toEqual([]);
  });

  it("hỏi danh tính trực tiếp: gửi, không đọc cookieStore", async () => {
    await fetchSessionUserDirect();

    expect(sentUrls).toHaveLength(1);
    expect(sentUrls[0]).toContain("/users/me");
    expect(cookieReads).toEqual([]);
  });
});

describe("khoá tĩnh: mọi lối gọi axios trực tiếp", () => {
  const SRC = path.resolve(__dirname, "../..");
  const DIRECT_CALL = /\baxios\.(?:create|request|get|post|put|patch|delete|head|options|postForm|putForm|patchForm)\s*[(<]|\baxios\(/g;
  const DISABLED = /\bwithXSRFToken: false\b/g;

  function productFiles(dir: string): string[] {
    return fs.readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
      const full = path.join(dir, entry.name);
      if (entry.isDirectory()) return ["test", "__tests__", "mocks"].includes(entry.name) ? [] : productFiles(full);
      return /\.tsx?$/.test(entry.name) && !/\.(test|spec|d)\.tsx?$/.test(entry.name) ? [full] : [];
    });
  }

  it("chỉ ba tệp gọi thẳng axios, mỗi lời gọi kèm `withXSRFToken: false`", () => {
    const found = productFiles(SRC)
      .map((file) => {
        // Bỏ dòng chú thích: cả hai mẫu dưới đều có thể xuất hiện trong lời giải thích.
        const code = fs
          .readFileSync(file, "utf8")
          .split(/\r?\n/)
          .filter((line) => !/^\s*(\/\/|\*|\/\*)/.test(line))
          .join("\n");
        return {
          file: path.relative(SRC, file).replaceAll("\\", "/"),
          calls: code.match(DIRECT_CALL)?.length ?? 0,
          disabled: code.match(DISABLED)?.length ?? 0,
        };
      })
      .filter((row) => row.calls > 0)
      .sort((a, b) => a.file.localeCompare(b.file));

    expect(found).toEqual([
      { file: "lib/api/client.ts", calls: 1, disabled: 1 },
      { file: "lib/api/refresh.ts", calls: 1, disabled: 1 },
      { file: "lib/auth/session-identity.ts", calls: 1, disabled: 1 },
    ]);
  });
});
