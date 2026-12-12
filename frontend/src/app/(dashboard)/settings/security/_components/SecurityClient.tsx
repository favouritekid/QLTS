// src/app/(dashboard)/settings/security/_components/SecurityClient.tsx
"use client";

import { useState, useEffect, useRef } from "react";
import { useRouter } from "next/navigation";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { triggerSuspiciousLoginBanner } from "@/components/layouts/SecurityBanner";
import { AlertCircle, CheckCircle2 } from "lucide-react";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import {
  useSessions,
  useRevokeSession,
  useRevokeAllOtherSessions,
} from "@/hooks/useSessions";
import { api } from "@/lib/api/client";
import { API_ENDPOINTS } from "@/lib/api/endpoints";
import type { UserSessionListResponse } from "@/lib/api/sessions";
import {
  secureAccountOutcome,
  sendSecureAccountRequest,
  startSecureAccountPasswordChange,
  startSecureAccountRelogin,
} from "@/lib/auth/secure-account-outcome";
import type {
  LoginHistoryResponse,
  ConfirmLoginRequest,
  ConfirmLoginResponse,
  SecureAccountResponse,
} from "@/types/security";
import { SuspiciousLoginsSection } from "./SuspiciousLoginsSection";
import { ActiveSessionsSection } from "./ActiveSessionsSection";
import { LoginHistorySection } from "./LoginHistorySection";
import { SecureAccountDialog } from "./SecureAccountDialog";

// ============================================================================
// API functions
// ============================================================================

async function fetchLoginHistory(): Promise<LoginHistoryResponse> {
  const { data } = await api.get<LoginHistoryResponse>(
    API_ENDPOINTS.SECURITY.LOGIN_HISTORY
  );
  return data;
}

async function confirmLogin(
  data: ConfirmLoginRequest
): Promise<ConfirmLoginResponse> {
  const { data: res } = await api.post<ConfirmLoginResponse>(
    API_ENDPOINTS.SECURITY.CONFIRM_LOGIN,
    data
  );
  return res;
}

async function secureAccount(loginId: number): Promise<SecureAccountResponse> {
  const { data } = await api.post<SecureAccountResponse>(
    API_ENDPOINTS.SECURITY.SECURE_ACCOUNT,
    null,
    { params: { login_id: loginId } }
  );
  return data;
}

// ============================================================================
// SecurityClient
// ============================================================================

interface SecurityClientProps {
  initialSessionsData?: UserSessionListResponse;
}

export function SecurityClient({ initialSessionsData }: SecurityClientProps) {
  const router = useRouter();
  const queryClient = useQueryClient();

  // ---- Shared UI state ----
  const [successMessage, setSuccessMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [secureDialogOpen, setSecureDialogOpen] = useState(false);
  const [selectedLoginId, setSelectedLoginId] = useState<number | null>(null);

  // Gói socket việc 1 lượt 3 (D — Codex Q-3): MỖI câu báo / câu lỗi giữ hẹn giờ tự xoá của riêng nó. Đặt câu mới thì huỷ
  // hẹn giờ của câu cũ — không thì hẹn giờ 5 s / 3 s của thao tác TRƯỚC xoá mất câu báo mới (vd câu "đang chuyển đến trang
  // đăng nhập" của nhánh `relogin`, phải đọc được suốt 2 s chờ).
  const successTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const errorTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  // Lượt 5 (T4 — owner 12-12-2026): câu báo của "Bảo mật tài khoản" là câu CUỐI của trang — nó phải đọc được tới lúc rời
  // trang (2 s tính từ lúc xuất hiện). Phản hồi về muộn của thao tác KHÁC (vd "Là tôi" — `confirmMutation`) không được ghi
  // đè nó, cũng không được đặt hẹn giờ tự xoá nó.
  const finalMessageShownRef = useRef(false);

  /** Đặt câu báo; `clearAfterMs` = tự xoá sau chừng ấy, bỏ trống = giữ tới khi có câu khác / rời trang. */
  const showSuccess = (message: string, clearAfterMs?: number) => {
    if (finalMessageShownRef.current) return;
    if (successTimerRef.current !== null) clearTimeout(successTimerRef.current);
    successTimerRef.current = null;
    setSuccessMessage(message);
    if (clearAfterMs !== undefined) {
      successTimerRef.current = setTimeout(() => {
        successTimerRef.current = null;
        setSuccessMessage(null);
      }, clearAfterMs);
    }
  };

  /**
   * Câu báo cuối (T4): đặt rồi khoá — mọi `showSuccess` sau đó bị bỏ qua. Không hẹn giờ tự xoá. Một kết quả "Bảo mật tài
   * khoản" MỚI hơn vẫn thay được câu cuối cũ (cùng loại câu, cùng lối rời trang).
   */
  const showFinalMessage = (message: string) => {
    finalMessageShownRef.current = false;
    showSuccess(message);
    finalMessageShownRef.current = true;
  };

  /** Cùng khuôn cho câu lỗi; `null` = xoá câu lỗi (kèm huỷ hẹn giờ của nó). */
  const showError = (message: string | null, clearAfterMs?: number) => {
    if (errorTimerRef.current !== null) clearTimeout(errorTimerRef.current);
    errorTimerRef.current = null;
    setError(message);
    if (message !== null && clearAfterMs !== undefined) {
      errorTimerRef.current = setTimeout(() => {
        errorTimerRef.current = null;
        setError(null);
      }, clearAfterMs);
    }
  };

  // ---- Data queries (parallel) ----
  const { data: sessionsData } = useSessions({
    initialData: initialSessionsData,
  });
  const { data: loginHistoryData } = useQuery({
    queryKey: ["loginHistory"],
    queryFn: fetchLoginHistory,
    staleTime: 60 * 1000,
  });

  // ---- Session mutations ----
  const revokeSessionMutation = useRevokeSession();
  const revokeAllOthersMutation = useRevokeAllOtherSessions();

  // ---- Login history mutations ----
  const confirmMutation = useMutation({
    mutationFn: confirmLogin,
    onSuccess: (response) => {
      queryClient.invalidateQueries({ queryKey: ["loginHistory"] });
      // Option-B Commit 6: ``["suspiciousCount"]`` invalidate removed.
      // No ``useQuery`` in the codebase ever consumed that key — the
      // real banner count comes from the BE login response (Commit 5)
      // + the SocketHandler bump listener (Commit 8). This was a
      // no-op cache invalidation left over from a hook that never
      // shipped.
      showSuccess(
        response.device_trusted
          ? "Đã xác nhận đăng nhập và thêm thiết bị vào danh sách tin cậy."
          : "Đã xác nhận đăng nhập.",
        5000
      );
    },
    onError: () => {
      showError("Không thể xác nhận đăng nhập. Vui lòng thử lại.", 5000);
    },
  });

  const secureMutation = useMutation({
    // Lượt 3: gửi qua `sendSecureAccountRequest` — chụp dấu phiên NGAY TRƯỚC khi gửi (A) và báo socket rằng tab đang chờ
    // câu trả lời của chính nó (G).
    mutationFn: (loginId: number) => sendSecureAccountRequest(() => secureAccount(loginId)),
    onSuccess: ({ response, sentStamp }) => {
      const outcome = secureAccountOutcome(response);
      setSecureDialogOpen(false);
      // Không hẹn giờ tự xoá: câu này phải còn tới lúc rời trang (2 s); `showSuccess` huỷ hẹn giờ của câu báo trước (D).
      // Lượt 5 (T4): câu CUỐI — phản hồi muộn của thao tác khác không ghi đè / không tự xoá nó.
      showFinalMessage(outcome.message);
      const next = outcome.next;
      if (next.kind === "relogin") {
        // Mọi phiên (kể cả phiên này) đã bị thu hồi: KHÔNG refetch (chỉ ra 401). Quyết bằng dấu lúc GỬI trước (tab khác
        // đã đăng nhập ⇒ tải route kiểm phiên ngay, không dọn); rồi dọn phiên + chặn request NGAY, câu báo ở trên vẫn
        // hiện; hết 2 s mới rời trang (tới route kiểm phiên), và quyết lại lúc đó. MỘT lời gọi chung với màn hình Lịch sử
        // đăng nhập — xem `startSecureAccountRelogin`.
        startSecureAccountRelogin(sentStamp);
        return;
      }
      // F131: cờ đã bật ⇒ login history / sessions giờ chỉ ra 403; chỉ làm mới
      // `/users/me` (vẫn đọc được) để form thấy cờ.
      // ``["suspiciousCount"]`` removed — see confirmMutation comment above.
      queryClient.invalidateQueries({ queryKey: ["auth", "me"] });
      // Lượt 4 (T3): hẹn giờ dùng chung kiểm lại dấu lúc GỬI ĐÚNG LÚC chạy — phiên đã đổi trong 2 s chờ ⇒ không đưa
      // phiên mới tới form của phiên này. Câu báo giữ nguyên tới lúc ấy (không hẹn giờ tự xoá).
      startSecureAccountPasswordChange(sentStamp, () => {
        setSuccessMessage(null);
        router.push(next.url);
      });
    },
    onError: () => {
      showError("Không thể bảo mật tài khoản. Vui lòng thử lại.", 5000);
    },
  });

  // ---- Handlers ----
  const sessions = sessionsData?.sessions || [];

  const handleRevokeSession = async (sessionId: number) => {
    try {
      showError(null);
      await revokeSessionMutation.mutateAsync(sessionId);
      showSuccess("Thu hồi phiên thành công", 3000);
    } catch {
      showError("Không thể thu hồi phiên. Vui lòng thử lại.");
    }
  };

  const handleRevokeAllOthers = async () => {
    try {
      showError(null);
      const currentSession = sessions.find((s) => s.is_current);
      if (!currentSession) {
        showError("Không thể xác định phiên hiện tại.");
        return;
      }
      await revokeAllOthersMutation.mutateAsync({
        currentSessionId: currentSession.id,
      });
      showSuccess("Thu hồi tất cả phiên khác thành công", 3000);
    } catch {
      showError("Không thể thu hồi phiên. Vui lòng thử lại.");
    }
  };

  const handleConfirmLogin = (loginId: number) => {
    showError(null);
    confirmMutation.mutate({ login_id: loginId, trust_device: true });
  };

  const handleSecureClick = (loginId: number) => {
    setSelectedLoginId(loginId);
    setSecureDialogOpen(true);
  };

  const handleSecureConfirm = () => {
    if (selectedLoginId !== null) {
      secureMutation.mutate(selectedLoginId);
    }
  };

  // ---- Derived data ----
  const suspiciousLogins =
    loginHistoryData?.items.filter(
      (item) => item.is_suspicious && !item.user_response
    ) || [];

  // Section 3: full audit trail (read-only, no exclusions)
  const historyItems = loginHistoryData?.items || [];

  const isSessionsLoading =
    revokeSessionMutation.isPending || revokeAllOthersMutation.isPending;

  // ---- Sync SecurityBanner with suspicious count ----
  useEffect(() => {
    triggerSuspiciousLoginBanner(suspiciousLogins.length);
  }, [suspiciousLogins.length]);

  return (
    <div className="max-w-4xl space-y-8">
      {/* Shared success/error alerts */}
      {successMessage && (
        <Alert className="border-success-500 bg-success-50">
          <CheckCircle2 className="text-success-600 h-4 w-4" />
          <AlertTitle className="text-success-800">Thành công</AlertTitle>
          <AlertDescription className="text-success-700">
            {successMessage}
          </AlertDescription>
        </Alert>
      )}

      {error && (
        <Alert variant="destructive">
          <AlertCircle className="h-4 w-4" />
          <AlertTitle>Lỗi</AlertTitle>
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}

      {/* Section 1: Suspicious logins (hidden if none) */}
      <SuspiciousLoginsSection
        items={suspiciousLogins}
        onConfirm={handleConfirmLogin}
        onSecure={handleSecureClick}
      />

      {/* Section 2: Active sessions */}
      <ActiveSessionsSection
        sessions={sessions}
        onRevokeSession={handleRevokeSession}
        onRevokeAllOthers={handleRevokeAllOthers}
        isLoading={isSessionsLoading}
      />

      {/* Section 3: Login history audit trail (excludes pending suspicious) */}
      <LoginHistorySection items={historyItems} />

      {/* Secure account confirmation dialog */}
      <SecureAccountDialog
        open={secureDialogOpen}
        onOpenChange={setSecureDialogOpen}
        onConfirm={handleSecureConfirm}
        isPending={secureMutation.isPending}
      />
    </div>
  );
}
