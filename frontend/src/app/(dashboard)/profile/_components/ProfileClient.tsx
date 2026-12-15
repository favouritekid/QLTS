// src/app/(dashboard)/profile/_components/ProfileClient.tsx
"use client";

import { useEffect } from "react";
import { toast } from "sonner";

import { useAuth } from "@/hooks/useAuth";
import { SHOWN_USER_KEY } from "@/lib/auth/session-switch-notice";
import { EditProfileForm } from "@/components/forms/EditProfileForm";
import { PageContainer } from "@/components/layouts/PageContainer";
import { PageHeader } from "@/components/layouts/PageHeader";
import { routes } from "@/lib/navigation/routes";
import type { User } from "@/types/api.types";

interface ProfileClientProps {
  initialUser?: User;
}

export function ProfileClient({ initialUser }: ProfileClientProps) {
  // Use hook with initialData for hydration
  useAuth({ initialData: initialUser });

  // Việc 1 lượt 2 (I16): trang trước rời đi vì phiên đổi / mất và để lại dấu "người đang hiện". Người máy chủ vừa trả cho
  // trang này (`initialUser`) khác người ấy ⇒ báo đúng MỘT lần (dấu bị lấy đi; tải lại không báo lại).
  const initialUserId = initialUser?.id;
  useEffect(() => {
    let raw: string | null = null;
    try {
      raw = window.sessionStorage.getItem(SHOWN_USER_KEY);
    } catch {
      raw = null;
    }
    const previousId = raw !== null && /^\d+$/.test(raw) ? Number(raw) : null;
    if (previousId !== null && previousId !== initialUserId) {
      toast.info("Phiên đăng nhập đã chuyển sang tài khoản khác.");
    }
  }, [initialUserId]);

  return (
    <PageContainer maxWidth="md">
      {/* Tiêu đề = nhãn của trang ở `routes.ts` (MỘT nguồn: breadcrumb, "Gần đây", Ctrl+K, menu tài khoản cùng chữ). */}
      <PageHeader
        title={routes.profile.label}
        description="Quản lý thông tin hồ sơ và cài đặt của bạn."
      />
      <EditProfileForm />
    </PageContainer>
  );
}
