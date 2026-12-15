"use client";

/**
 * Bootstrap làm mới phiên.
 *
 * Middleware đưa người dùng tới đây khi `access_token` đã hết hạn nhưng
 * `refresh_token` (30 ngày, `Path=/api`) nhiều khả năng vẫn sống — middleware
 * không đọc được cookie đó nên không tự kết luận được. Trang này chạy phía
 * client, nơi `/api/auth/refresh` gọi được, rồi quay lại đúng URL cũ.
 *
 * Vì sao phải là một trang riêng thay vì cho request đi thẳng vào route cũ:
 * Server Component sẽ fetch ngay bằng token hết hạn, backend trả 401 và
 * `lib/api/server.ts` mới chuyển sang đây (`source=server_401`) — muộn hơn một
 * lượt dựng trang hỏng. (Trước kia nó chuyển `/login?force_login=true` và
 * proxy xoá sạch cả `refresh_token`; nay proxy không xoá cookie nào — việc 1.)
 */
import { useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import { Loader2 } from "lucide-react";

import {
  refreshAccessToken,
  refreshForNewCsrf,
  shouldClearAuthCookies,
} from "@/lib/api/refresh";
import { captureSessionStamp, isApiLoggedOut, provesSameSession } from "@/lib/api/session-flags";
import { rememberShownUserFromStore } from "@/lib/auth/session-switch-notice";
import { buildLoginRedirect, isValidRedirect } from "@/lib/auth/login-redirect";
import { parseSr, stripSr, withSr } from "@/lib/auth/sr-marker";
import { clearClientAuthState } from "@/lib/auth/clear-client-auth-state";
import { Button } from "@/components/ui/button";

const DEFAULT_TARGET = "/dashboard";

/**
 * F127 hướng C — câu của màn `failed`.
 *
 * Màn này là MỘT màn chung cho mọi lỗi KHÔNG terminal: `safe-retryable`,
 * `nonterminal-stop`, cả bảy lý do `ambiguous` (`no-store`, `write-failed`,
 * `network`, `server`, `no-proof`, `stale-attempt`, `wait-timeout`) và lỗi lạ.
 * Với phần lớn các ca đó trang KHÔNG biết phiên còn hay mất, nên câu cũ
 * "Phiên của bạn vẫn còn hiệu lực" là một khẳng định không có căn cứ. Câu mới
 * chỉ nói điều trang thật sự biết.
 */
// Owner duyệt nguyên văn 26-11-2026 (R5). Đổi chữ ⇒ phải xin duyệt lại; test
// `SessionRefreshBootstrap.test.tsx` ghim nguyên văn câu này.
export const SESSION_REFRESH_FAILED_MESSAGE =
  "Hệ thống chưa xác nhận được phiên đăng nhập của bạn, có thể do mạng chập chờn hoặc máy chủ đang bận. Bạn có thể đăng nhập lại ngay, hoặc thử lại sau giây lát.";

// Phân loại "phiên đã chết thật" hay "lỗi tạm thời" dùng CHUNG
// `shouldClearAuthCookies` với interceptor 401 và CSRF-recovery trong
// `lib/api/client.ts`. Trang này từng giữ một bản sao vì hàm kia nằm trên
// nhánh #525 chưa merge; #525 đã vào `main` (ba057061) nên bản sao đã được gỡ.
//
// Hai bản sao của cùng một quyết định là thứ tự nó sẽ lệch: chỉ cần thêm một mã
// terminal ở một nơi là bootstrap và interceptor kết luận khác nhau về CÙNG một
// lỗi, và người dùng gặp hành vi khác nhau tuỳ chỗ lỗi nổ ra.

export function SessionRefreshBootstrap() {
  // Không dùng `router` nữa: mọi lối rời trang này đều là hard navigation
  // (`window.location`) để cả state client lẫn module-level cache chết theo
  // document — đúng giả định mà `2c` dựa vào khi bỏ `queryClient.clear()`.
  const searchParams = useSearchParams();
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);

  const requested = searchParams.get("redirect");
  const target = isValidRedirect(requested) ? requested : DEFAULT_TARGET;
  // Việc 1 Đ2 / W3.4: `csrf=1` — tới từ hộp thoại đăng xuất nhánh 403 `CSRF_*`. Chỉ quay lại đích khi có mã chống giả mạo MỚI
  // và CHỨNG MINH được vẫn cùng phiên lúc tới trang; không có lối tự gửi lại lệnh đăng xuất (người dùng bấm lại "Đăng xuất").
  const requireNewCsrf = searchParams.get("csrf") === "1";

  useEffect(() => {
    // ⚠️ KHÔNG dùng ref "đã chạy rồi" để chặn lần mount thứ hai của StrictMode:
    // effect đầu bị cleanup (cancelled = true) nên kết quả của nó bị bỏ qua,
    // còn effect thứ hai lại thấy ref đã bật và không làm gì → trang treo vĩnh
    // viễn ở "Đang làm mới phiên đăng nhập…".
    // `refreshAccessToken()` vốn đã single-flight: lần gọi thứ hai chia sẻ
    // đúng promise đang bay, nên để nó chạy là an toàn và tự khỏi treo.
    let cancelled = false;

    (async () => {
      // Dấu phiên lúc bắt đầu lượt này (mỗi lần "Thử lại" là một lượt mới).
      const stamp = captureSessionStamp();
      let fresh = false;
      let failure: unknown = null;
      let refreshFailed = false;
      try {
        if (requireNewCsrf) {
          fresh = await refreshForNewCsrf();
        } else {
          await refreshAccessToken();
        }
      } catch (error) {
        failure = error;
        refreshFailed = true;
      }
      if (cancelled) return;

      if (requireNewCsrf) {
        // (A) Tab đã bị chặn request (vd. lệch danh tính sau làm mới ⇒ `hardLogoutSessionMismatch` đã tự điều hướng): không
        // điều hướng lần nữa.
        if (isApiLoggedOut()) return;
        // (B) Không chứng minh được vẫn là phiên lúc tới trang (tab khác đăng nhập, kỷ nguyên mất, bộ nhớ ném) — xét trên CẢ
        // đường thành công lẫn đường lỗi ⇒ trang kiểm phiên, không về đích.
        if (!refreshFailed && !provesSameSession(stamp)) {
          // I16: phiên có thể đã là của người khác ⇒ dấu "người đang hiện" trước khi rời trang.
          rememberShownUserFromStore();
          window.location.replace(buildLoginRedirect(null, { forceLogin: true }));
          return;
        }
      }

      if (!refreshFailed) {
        // (D) `csrf=1` mà không có mã MỚI (nhật ký báo tab khác vừa làm mới nên không POST; cookie vắng / còn mã cũ) ⇒ màn
        // thất bại với "Đăng nhập lại" / "Thử lại" (owner D7).
        if (requireNewCsrf && !fresh) {
          setFailed(true);
          return;
        }
        // 🔴 Gắn marker `_sr` TẠI ĐÂY — đây là lối đi thật của vòng cứu phiên.
        //
        // Nắp chống lặp trong `proxy.ts` đọc số vòng từ chính URL đích, nên nó
        // chỉ đếm được nếu có ai GHI con số ấy. Lối duy nhất ghi marker trước
        // đây là nhánh shortcut của proxy, mà nhánh đó đòi access token CÒN
        // HẠN — tức đúng ca không bao giờ xảy ra khi người dùng đang kẹt.
        // Production đo được `0/5.513` URL mang `_sr`: nắp chưa đóng lần nào.
        //
        // Dùng chung `lib/auth/sr-marker` với proxy: nắp chỉ có nghĩa khi hai
        // phía đọc và ghi CÙNG một cách.
        //
        // `replace` để nút Back không quay lại chính trang bootstrap này.
        window.location.replace(withSr(target, parseSr(target) + 1));
        return;
      }

      {
        // (C) Làm mới lỗi — như trước (cả hai chế độ).
        const error = failure;
        if (shouldClearAuthCookies(error)) {
          // Hết phiên THẬT (chỉ `terminal`: 401 / REFRESH_ABUSE_LOCKED) → đây là
          // lối DUY NHẤT được dùng `force_login`, và nó giữ return-url để đăng
          // nhập xong quay lại đúng chỗ.
          //
          // Dọn state client NGAY, không đợi `LoginSessionResetGate`. Gate là
          // lớp ngoài và nó chỉ chạy sau khi `/login` đã mount; từ đây tới đó
          // là một quãng hard navigation mà `auth.store` vẫn còn `user` của
          // phiên đã chết — đủ để bất kỳ component nào còn sống kịp hỏi
          // `/users/me` bằng danh tính đó. Hai lớp cùng gọi MỘT hàm nên chúng
          // không thể lệch nhau.
          //
          // Cố ý KHÔNG `noteSessionTransition` ở đây: không có bằng chứng nào
          // là cookie refresh đã mất (việc 1: lớp đầu web không xoá cookie nữa),
          // nên nhật ký phải sống tới khi đăng nhập / đăng xuất thành công.
          clearClientAuthState();
          // 🔴 `stripSr`: marker KHÔNG được đi sang `/login`. Nếu nó đi theo,
          // đăng nhập lại xong người dùng đáp xuống `X?_sr=2` và chu kỳ SAU
          // chạm nắp ngay từ vòng đầu — một lần hết hạn token bình thường biến
          // thành một lần bị đá thẳng về trang đăng nhập. Cùng bất biến với
          // `proxy.ts` ở nhánh chạm nắp.
          //
          // `target` đã qua `isValidRedirect` ở trên, nên `stripSr` (vốn parse
          // bằng `new URL`) chạy trên một giá trị ĐÃ ĐƯỢC LỌC — đúng thứ tự
          // lọc-trước-strip-sau.
          window.location.replace(
            buildLoginRedirect(stripSr(target), {
              forceLogin: true,
              reason: "session_expired",
            }),
          );
          return;
        }

        // Tạm thời: KHÔNG xoá cookie, không đá về /login — để người dùng thử lại.
        console.warn("[SessionRefresh] Làm mới phiên thất bại tạm thời:", error);
        setFailed(true);
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [target, attempt, requireNewCsrf]);

  if (failed) {
    return (
      <div className="flex min-h-screen flex-col items-center justify-center gap-4 px-6 text-center">
        <h1 className="text-lg font-semibold">Chưa làm mới được phiên đăng nhập</h1>
        <p className="max-w-md text-sm text-muted-foreground">
          {SESSION_REFRESH_FAILED_MESSAGE}
        </p>
        {/*
          F127 hướng C: *Đăng nhập lại* đứng TRƯỚC và là nút chính; *Thử lại*
          là nút phụ. Khi trang không xác nhận được phiên, lối chắc chắn thoát
          ra được là đăng nhập lại — thử lại chỉ giúp khi lỗi thật sự tạm thời.
        */}
        <div className="flex gap-3">
          <Button
            onClick={() => {
              // 🔴 `reauth`, KHÔNG phải `force_login`.
              //
              // Tới được màn này nghĩa là lỗi KHÔNG terminal (nhánh terminal đã
              // điều hướng thẳng ở effect trên): trang KHÔNG chứng minh được
              // phiên đã chết. Đăng nhập lại ở đây vì thế phải giữ
              // `refresh_token` — dùng `force_login` là tự tay biến một lỗi có
              // thể chỉ là tạm thời thành mất phiên 30 ngày, đúng triệu chứng
              // cả kế hoạch này sinh ra để chữa.
              const url = new URL("/login", window.location.origin);
              url.searchParams.set("reauth", "true");
              // Lối thoát thứ hai, cùng bất biến với nhánh terminal ở trên: vá
              // một lối mà quên lối kia thì marker vẫn rò, chỉ khó gặp hơn.
              const clean = stripSr(target);
              if (isValidRedirect(clean)) {
                url.searchParams.set("redirect", clean);
              }
              window.location.assign(url.toString());
            }}
          >
            Đăng nhập lại
          </Button>
          <Button
            variant="outline"
            onClick={() => {
              setFailed(false);
              setAttempt((n) => n + 1);
            }}
          >
            Thử lại
          </Button>
        </div>
      </div>
    );
  }

  return (
    <div className="flex min-h-screen flex-col items-center justify-center gap-3">
      <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
      <p className="text-sm text-muted-foreground">Đang làm mới phiên đăng nhập…</p>
    </div>
  );
}
