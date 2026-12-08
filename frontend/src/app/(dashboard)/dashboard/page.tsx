// src/app/(dashboard)/dashboard/page.tsx
/**
 * ✅ PHASE 1 - WEEK 3 - DAY 2: Dashboard Server Component
 *
 * REFACTOR: Client Component → Hybrid Server Component
 *
 * Benefits:
 * - SSR: User data and statistics rendered on server
 * - Faster initial load with authenticated user context
 * - Maintains interactive features (logout button)
 * - Better UX with immediate data display
 *
 * K6: only roles whose home is the dashboard alias (Admin only, since owner decision 05-12-2026 (a)) stay here; every other
 * role is sent to ITS OWN home by `homePathForRole` (`lib/auth/home-path.ts`) — manager → performance page (this page calls
 * `GET /api/admin/users/statistics`, which the server refuses with 403 for Manager), officer → performance page,
 * accountant → finance overview (R138), collaborator → CTV page, "user" → notifications, unknown role → profile.
 * This dashboard is for Admin only (system administration)
 */

import { Suspense } from 'react';
import { redirect } from 'next/navigation';
import { cookies } from 'next/headers';
import { serverApi } from '@/lib/api/server';
import { getCachedUserStatistics } from '@/lib/api/cached-data';
import { DASHBOARD_PATH, homePathForRole } from '@/lib/auth/home-path';
import { DashboardClient } from './_components/DashboardClient';

/**
 * Loading component
 */
function DashboardLoading() {
  return (
    <div className="flex min-h-[60vh] items-center justify-center">
      <div className="space-y-4 text-center">
        <div className="border-primary mx-auto h-8 w-8 animate-spin rounded-full border-4 border-t-transparent" />
        <p className="text-muted-foreground text-sm">Đang tải bảng điều khiển...</p>
      </div>
    </div>
  );
}

/**
 * Server Component - Fetches initial user and statistics data
 *
 * ✅ Statistics now use `use cache` for faster subsequent loads
 * K6: redirects every role other than Admin to its own home (single table, `homePathForRole`)
 */
async function DashboardPageContent() {
  // ✅ Fetch current user on server (user-specific, not cached)
  const initialUser = await serverApi.users.getCurrentUser();

  // K6: trang quản trị này chỉ dành cho vai có trang chủ = `/dashboard` (Admin; Quản lý đã rời đi từ 05-12-2026). Mọi vai khác về TRANG CHỦ CỦA
  // CHÍNH VAI ẤY theo bảng duy nhất `homePathForRole` — trước đây tất cả (kể cả vai "user" và vai lạ) bị đẩy sang
  // `/dashboard/officer` rồi nhận "Không có quyền truy cập". `proxy.ts` đã rẽ `/dashboard` trước khi tới đây; đây là lớp phụ
  // cùng đọc bảng ấy (người dùng null ⇒ vai vắng ⇒ trang dự phòng, không bao giờ ở lại trang quản trị).
  const cookieStore = await cookies();
  const cookieHeader = cookieStore.toString();
  const layThongKe = () => getCachedUserStatistics(cookieHeader);
  const earlyStats = cookieHeader ? await layThongKe() : undefined;

  const home = homePathForRole(initialUser?.role);
  if (home !== DASHBOARD_PATH) {
    redirect(home);
  }

  // ✅ Fetch statistics for admin (CACHED) — only Admin reaches here (Manager gets 403 on this endpoint and is redirected above)
  const initialStats = earlyStats ?? (await layThongKe());

  return (
    <DashboardClient
      initialUser={initialUser}
      initialStats={initialStats}
    />
  );
}


/**
 * Page Component (Server Component)
 */
export default function DashboardPage() {
  return (
    <Suspense fallback={<DashboardLoading />}>
      <DashboardPageContent />
    </Suspense>
  );
}
