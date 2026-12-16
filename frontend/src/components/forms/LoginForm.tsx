// src/components/forms/LoginForm.tsx
"use client";

import { useState, useEffect } from "react";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import * as z from "zod";
import Link from "next/link";
import { AlertCircle, Clock, Eye, EyeOff, Info } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  Form,
  FormControl,
  FormField,
  FormItem,
  FormLabel,
  FormMessage,
} from "@/components/ui/form";
import { Input } from "@/components/ui/input";
import { useAuth } from "@/hooks/useAuth";
import { useCountdown } from "@/hooks/useCountdown";
import { clearClientAuthState } from "@/lib/auth/clear-client-auth-state";
import { endSessionSwitch } from "@/lib/auth/session-switch-notice";
import { isAuthStateUnavailable } from "@/lib/api/error-codes";
import { noteSessionTransition } from "@/lib/api/refresh";
import type { ClearTrigger } from "@/lib/api/refresh-coordination/lifecycle";
import { getLoginReasonMessage } from "@/lib/auth/login-reason-message";
import { MfaVerifyForm } from "./MfaVerifyForm";
import type { LoginRequest } from "@/types/api.types";

const loginSchema = z.object({
  username: z.string().min(1, { message: "Tên đăng nhập là bắt buộc" }),
  password: z.string().min(1, { message: "Mật khẩu là bắt buộc" }),
});

type LoginFormValues = z.infer<typeof loginSchema>;

/** Fallback when the backend's AUTH_STATE_UNAVAILABLE 503 carries no `detail`. */
const AUTH_STATE_UNAVAILABLE_MESSAGE =
  "Hệ thống xác thực tạm thời không sẵn sàng. Vui lòng thử lại sau.";

function getLoginErrorMessage(error: unknown): string | undefined {
  if (!error) return undefined;

  const axiosError = error as {
    response?: { status?: number; data?: { detail?: string } };
  };
  const status = axiosError.response?.status;
  const detail = axiosError.response?.data?.detail;

  if (status === 429) {
    // Backend sends Vietnamese message with remaining time for account lockout
    if (typeof detail === "string" && detail.length > 0) return detail;
    return "Quá nhiều lần thử đăng nhập. Vui lòng đợi trước khi thử lại.";
  }
  if (status === 401) {
    return "Tên đăng nhập hoặc mật khẩu không đúng.";
  }
  // The backend could not verify the account lockout state. Only ITS 503 with
  // exactly this code: nginx's 503 (HTML body, no code) and a 503 with any
  // other code keep the generic message below. Nothing is known about the
  // account, so this is not the lockout message, and no countdown: the
  // backend's Retry-After is only a hint.
  if (isAuthStateUnavailable(axiosError.response)) {
    if (typeof detail === "string" && detail.length > 0) return detail;
    return AUTH_STATE_UNAVAILABLE_MESSAGE;
  }

  return "Đã xảy ra lỗi. Vui lòng thử lại.";
}

/**
 * Câu báo theo `?reason=<mã>` trên URL (gói C R43). Chỉ mã trong danh sách
 * trắng của `getLoginReasonMessage` ra chữ; mã lạ ⇒ `null`, không in lại gì.
 *
 * Chỉ gọi từ `LoginFormInner`, vốn chỉ được mount SAU effect của `LoginForm`
 * (tức luôn ở phía client) — nhưng vẫn rào `window` để không ném khi render
 * trên server.
 */
function readReasonNotice(): string | null {
  if (typeof window === "undefined") return null;
  return getLoginReasonMessage(new URLSearchParams(window.location.search).get("reason"));
}

function formatCountdown(totalSeconds: number): string {
  if (totalSeconds <= 0) return "0s";
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  if (minutes > 0) return `${minutes}m ${String(seconds).padStart(2, "0")}s`;
  return `${seconds}s`;
}

function getMfaErrorMessage(error: unknown): string | undefined {
  if (!error) return undefined;

  const axiosError = error as { response?: { status?: number; data?: { detail?: string } } };
  const status = axiosError.response?.status;
  const detail = axiosError.response?.data?.detail;

  if (status === 429) {
    if (typeof detail === "string" && detail.length > 0) return detail;
    return "Bạn đã nhập sai quá nhiều lần. Vui lòng đợi trước khi thử lại.";
  }
  if (status === 401) {
    return "Mã xác thực không đúng. Vui lòng kiểm tra và thử lại.";
  }

  return "Đã xảy ra lỗi. Vui lòng thử lại.";
}

/** Decode JWT exp claim (client-side, no verification) */
function getTokenRemainingSeconds(token: string): number {
  try {
    const payload = JSON.parse(atob(token.split(".")[1]));
    if (!payload.exp) return 0;
    return Math.max(0, Math.floor(payload.exp - Date.now() / 1000));
  } catch {
    return 0;
  }
}

function isMfaTokenInvalid(error: unknown): boolean {
  if (!error) return false;
  const axiosError = error as { response?: { status?: number; data?: { detail?: string } } };
  const detail = axiosError.response?.data?.detail?.toLowerCase() ?? "";
  return axiosError.response?.status === 401 && (
    detail.includes("expired") || detail.includes("already used")
  );
}

/**
 * Cổng dọn state client TRƯỚC khi trang đăng nhập chạm vào `useAuth()`.
 *
 * `auth.store` giữ `user` trong localStorage và `onRehydrateStorage` đặt
 * `isAuthenticated = !!state.user` (`auth.store.ts:85`). `useAuth()` lại có
 * `useQuery(["auth","me"], { enabled: isAuthenticated })`. Ghép hai điều đó
 * lại: mở `/login` với một phiên vừa chết là lập tức bắn `/users/me` bằng danh
 * tính cũ — request đó 401, đi vào đường refresh, và ở nhánh `reauth` thì đó
 * đúng là thứ ta vừa cố tránh.
 *
 * Vì vậy state phải sạch trước khi `LoginFormInner` — nơi DUY NHẤT gọi
 * `useAuth()` — được mount. Dọn trong `useEffect` chứ không trong render:
 * `clearClientAuthState()` ghi vào store, mà ghi store trong lúc render là
 * mutation giữa render pass.
 *
 * Đây là điểm hội tụ của MỌI lối terminal, kể cả nhánh middleware
 * `n>=2 → /login?reauth=true` vốn không hề mount trang bootstrap.
 */
export function LoginForm() {
  const [ready, setReady] = useState(false);

  useEffect(() => {
    // Đọc query bằng `window.location.search`, không `useSearchParams()`: hook
    // đó buộc trang phải có Suspense boundary và kéo cả trang login sang
    // client-side rendering. Effect thì luôn chạy phía client nên không cần.
    //
    // Việc 1, lượt 1: `force_login` KHÔNG còn là lối xoá nhật ký — lớp đầu web
    // (proxy) không xoá cookie nào nữa, `refresh_token` còn nguyên ⇒ chỉ dọn
    // state client, như `/login` trần.
    const query = new URLSearchParams(window.location.search);
    const trigger: ClearTrigger =
      query.get("reauth") === "true" ? "reauth" : "client-state-only";

    clearClientAuthState();
    // Việc 1 lượt 2 (I16): trang đăng nhập KẾT THÚC chế độ chuyển phiên — người dùng sắp tự đăng nhập, không còn "người cũ"
    // nào cần tránh; dấu vừa được lần dọn trên ghi lại cũng bị xoá. TRƯỚC khi `LoginFormInner` (nơi gọi `useAuth`) mount.
    endSessionSwitch();

    // Rule này cảnh báo cascading render — ở đây render thứ hai chính là MỤC
    // ĐÍCH, không phải tác dụng phụ: pass đầu cố ý không mount `LoginFormInner`
    // để `useAuth()` chưa chạy khi store còn bẩn. Hai lựa chọn thay thế đều tệ
    // hơn: dọn trong render (mutation giữa render pass, StrictMode gọi hai
    // lần), hoặc hoãn `setReady` qua `setTimeout` (đúng cùng một cascading
    // render, chỉ chậm thêm một tick và giấu ý định).
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setReady(true);

    // 🔴 Nhật ký refresh có vòng đời RIÊNG và hẹp hơn nhiều: trang đăng nhập
    // KHÔNG BAO GIỜ dọn nó (không lối vào nào ở đây chứng minh cookie refresh
    // đã mất). Một bản ghi `ambiguous` đang cấm POST phải sống tới khi đăng
    // nhập thành công. Việc phân loại nằm trong `clearJournalAfter`, ở đây chỉ
    // khai báo đúng mình tới từ lối nào.
    //
    // `.catch()` không phải phòng thủ thừa: promise bị bỏ rơi mà ném thì thành
    // unhandled rejection, và không ai bắt.
    void noteSessionTransition(trigger).catch(() => {});
  }, []);

  // Giữ khung để không nháy layout giữa lần render đầu và lúc form hiện ra.
  if (!ready) {
    return (
      <div
        aria-busy="true"
        aria-label="Đang chuẩn bị trang đăng nhập"
        className="min-h-[420px]"
      />
    );
  }

  return <LoginFormInner />;
}

function LoginFormInner() {
  const {
    login,
    verifyMfa,
    verifyMfaError,
    resetVerifyMfa,
    loginError,
    resetLogin,
    isLoading,
  } = useAuth();
  const [mfaRequired, setMfaRequired] = useState(false);
  const [mfaToken, setMfaToken] = useState<string | null>(null);
  // Khung báo "phiên": khởi tạo từ `?reason=` (R43) — cùng khung và cùng cách tắt
  // (gõ vào ô tên đăng nhập, hoặc gửi form) với câu "phiên xác thực đã hết hạn".
  const [sessionExpiredMsg, setSessionExpiredMsg] = useState<string | null>(readReasonNotice);
  const [mfaResetKey, setMfaResetKey] = useState(0);
  const [showPassword, setShowPassword] = useState(false);

  const loginCountdown = useCountdown(60);
  const mfaCountdown = useCountdown(60);
  const mfaSessionCountdown = useCountdown(300);

  // Start countdown when login gets rate limited
  useEffect(() => {
    if (!loginError) return;
    const axiosError = loginError as { response?: { status?: number; headers?: Record<string, string> } };
    if (axiosError.response?.status === 429) {
      const retryAfter = axiosError.response.headers?.["retry-after"];
      loginCountdown.start(retryAfter);
    }
  }, [loginError]); // eslint-disable-line react-hooks/exhaustive-deps

  // Start countdown when MFA gets rate limited
  useEffect(() => {
    if (!verifyMfaError) return;
    const axiosError = verifyMfaError as { response?: { status?: number; headers?: Record<string, string> } };
    if (axiosError.response?.status === 429) {
      const retryAfter = axiosError.response.headers?.["retry-after"];
      mfaCountdown.start(retryAfter);
    }
  }, [verifyMfaError]); // eslint-disable-line react-hooks/exhaustive-deps

  // Auto-clear login error when countdown finishes
  useEffect(() => {
    if (!loginCountdown.isActive && loginError) {
      const axiosError = loginError as { response?: { status?: number } };
      if (axiosError.response?.status === 429) {
        resetLogin();
      }
    }
  }, [loginCountdown.isActive]); // eslint-disable-line react-hooks/exhaustive-deps

  // Auto-clear MFA error when countdown finishes
  useEffect(() => {
    if (!mfaCountdown.isActive && verifyMfaError) {
      const axiosError = verifyMfaError as { response?: { status?: number } };
      if (axiosError.response?.status === 429) {
        resetVerifyMfa();
      }
    }
  }, [mfaCountdown.isActive]); // eslint-disable-line react-hooks/exhaustive-deps

  const form = useForm<LoginFormValues>({
    resolver: zodResolver(loginSchema),
    defaultValues: {
      username: "",
      password: "",
    },
  });

  function onSubmit(values: LoginFormValues) {
    resetLogin();
    setSessionExpiredMsg(null);
    // Reset stale MFA state from expired session
    setMfaRequired(false);
    setMfaToken(null);
    login(values as LoginRequest, {
      onSuccess: (response) => {
        if (response?.mfa_required && response?.mfa_token) {
          setMfaRequired(true);
          setMfaToken(response.mfa_token);
          // Start session countdown from JWT exp
          const remaining = getTokenRemainingSeconds(response.mfa_token);
          mfaSessionCountdown.start(String(remaining > 0 ? remaining : 300));
        }
      },
    });
  }

  function handleMfaSubmit(code: string) {
    if (mfaToken) {
      resetVerifyMfa();
      verifyMfa(
        { mfa_token: mfaToken, code },
        {
          onError: (error) => {
            if (isMfaTokenInvalid(error)) {
              // Token expired or already used → redirect back to login
              handleMfaCancel();
              setSessionExpiredMsg("Phiên xác thực đã hết hạn. Vui lòng đăng nhập lại.");
            } else {
              // Wrong code → reset input for retry
              setMfaResetKey((k) => k + 1);
            }
          },
        },
      );
    }
  }

  function handleMfaCancel() {
    setMfaRequired(false);
    setMfaToken(null);
    resetVerifyMfa();
    mfaCountdown.reset();
    mfaSessionCountdown.reset();
  }

  // Show MFA verification form (only while session countdown is active)
  if (mfaRequired && mfaToken && mfaSessionCountdown.isActive) {
    const isMfaRateLimited =
      verifyMfaError?.response?.status === 429 || mfaCountdown.isActive;

    return (
      <MfaVerifyForm
        key={mfaResetKey}
        onSubmit={handleMfaSubmit}
        onCancel={handleMfaCancel}
        isLoading={isLoading}
        errorMessage={
          mfaCountdown.isActive
            ? `Bạn đã nhập sai quá nhiều lần. Thử lại sau ${formatCountdown(mfaCountdown.seconds)}.`
            : getMfaErrorMessage(verifyMfaError)
        }
        isRateLimited={isMfaRateLimited}
        sessionSeconds={mfaSessionCountdown.seconds}
      />
    );
  }

  // Derive session expired message: either from explicit state or when MFA session timed out
  const displayExpiredMsg = sessionExpiredMsg ||
    (mfaRequired && mfaToken && !mfaSessionCountdown.isActive
      ? "Phiên xác thực đã hết hạn. Vui lòng đăng nhập lại."
      : null);

  const isLoginRateLimited =
    (loginError as { response?: { status?: number } })?.response?.status === 429 ||
    loginCountdown.isActive;
  const loginErrorMessage = getLoginErrorMessage(loginError);

  return (
    <div className="bg-card mx-auto w-full max-w-md space-y-6 rounded border p-6 shadow-md md:p-8">
      <div className="space-y-2 text-center">
        <h1 className="text-3xl font-bold font-display">Chào mừng trở lại</h1>
        <p className="text-muted-foreground">
          Nhập thông tin đăng nhập để truy cập tài khoản của bạn
        </p>
      </div>

      <Form {...form}>
        <form onSubmit={form.handleSubmit(onSubmit)} className="space-y-4">
          <FormField
            control={form.control}
            name="username"
            render={({ field }) => (
              <FormItem>
                <FormLabel>Tên đăng nhập</FormLabel>
                <FormControl>
                  <Input
                    placeholder="Tên đăng nhập"
                    autoComplete="username"
                    disabled={isLoading || isLoginRateLimited}
                    {...field}
                    onChange={(e) => {
                      field.onChange(e);
                      if (loginError) resetLogin();
                      if (sessionExpiredMsg || mfaRequired) {
                        setSessionExpiredMsg(null);
                        setMfaRequired(false);
                        setMfaToken(null);
                      }
                    }}
                  />
                </FormControl>
                <FormMessage />
              </FormItem>
            )}
          />

          <FormField
            control={form.control}
            name="password"
            render={({ field }) => (
              <FormItem>
                <div className="flex items-center justify-between">
                  <FormLabel>Mật khẩu</FormLabel>
                  <Link
                    href="/forgot-password"
                    className="text-primary text-sm hover:underline"
                  >
                    Quên mật khẩu?
                  </Link>
                </div>
                <FormControl>
                  <div className="relative">
                    <Input
                      type={showPassword ? "text" : "password"}
                      placeholder="••••••••"
                      autoComplete="current-password"
                      disabled={isLoading || isLoginRateLimited}
                      {...field}
                      onChange={(e) => {
                        field.onChange(e);
                        if (loginError) resetLogin();
                      }}
                    />
                    <button
                      type="button"
                      className="text-muted-foreground hover:text-foreground absolute right-3 top-1/2 -translate-y-1/2"
                      onClick={() => setShowPassword((prev) => !prev)}
                      aria-label={showPassword ? "Ẩn mật khẩu" : "Hiện mật khẩu"}
                    >
                      {showPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                    </button>
                  </div>
                </FormControl>
                <FormMessage />
              </FormItem>
            )}
          />

          {/* Session expired info */}
          {displayExpiredMsg && !loginErrorMessage && (
            <div
              role="status"
              className="flex items-center gap-2 rounded-md bg-blue-50 px-3 py-2.5 text-sm text-blue-700 dark:bg-blue-950 dark:text-blue-300"
            >
              <Info className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{displayExpiredMsg}</span>
            </div>
          )}

          {/* Inline error message */}
          {loginErrorMessage && (
            <div
              role="alert"
              className={`flex items-center gap-2 rounded-md px-3 py-2.5 text-sm ${
                isLoginRateLimited
                  ? "bg-orange-50 text-orange-700 dark:bg-orange-950 dark:text-orange-300"
                  : "bg-destructive/10 text-destructive"
              }`}
            >
              {isLoginRateLimited ? (
                <Clock className="h-4 w-4 shrink-0" aria-hidden="true" />
              ) : (
                <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
              )}
              <span>
                {isLoginRateLimited && loginCountdown.isActive
                  ? `Tài khoản tạm bị khóa. Thử lại sau ${formatCountdown(loginCountdown.seconds)}.`
                  : loginErrorMessage}
              </span>
            </div>
          )}

          <Button
            type="submit"
            className="w-full"
            disabled={isLoading || isLoginRateLimited}
          >
            {isLoading ? "Đang đăng nhập…" : "Đăng nhập"}
          </Button>
        </form>
      </Form>

      <p className="text-muted-foreground mt-4 text-center text-sm">
        Chưa có tài khoản?{" "}
        <Link
          href="/register"
          className="text-primary font-medium hover:underline"
        >
          Đăng ký
        </Link>
      </p>
    </div>
  );
}
