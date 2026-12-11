import { Suspense } from "react";
import { redirect } from "next/navigation";
import { Skeleton } from "@/components/ui/skeleton";
import { PageContainer } from "@/components/layouts/PageContainer";
import { Card, CardContent } from "@/components/ui/card";
import { serverApi } from "@/lib/api/server";
import { homePathForRole } from "@/lib/auth/home-path";
import { OFFICER_COLLABORATORS_PATH, canRoleOpenPath } from "@/lib/auth/route-access";
import { OfficerCollaboratorsClient } from "./_components/OfficerCollaboratorsClient";

function CollaboratorsLoading() {
  return (
    <PageContainer maxWidth="xl">
      <div className="space-y-2">
        <Skeleton className="h-8 md:h-9 w-48 sm:w-64" />
        <Skeleton className="h-5 w-64 sm:w-96" />
      </div>
      <Card>
        <CardContent className="p-4 md:p-6 space-y-4">
          {Array.from({ length: 5 }).map((_, i) => (
            <Skeleton key={i} className="h-16 w-full" />
          ))}
        </CardContent>
      </Card>
    </PageContainer>
  );
}

async function PageContent() {
  // Cổng PHỤ (NỢ-1 sau L3b): luật "chỉ Cán bộ" của đường này nằm ở lớp đường dùng chung (`lib/auth/route-access.ts` — bảng
  // `ROLE_ONLY_ROUTES`; proxy chặn trước theo vai trong mã thông hành, menu / Ctrl+K / "Gần đây" ẩn theo cùng hàm). Ở đây chỉ HỎI
  // lại đúng hàm ấy với vai từ `/users/me` (nguồn tin cậy hơn mã thông hành không ký) — không viết lại luật lần hai.
  const user = await serverApi.users.getCurrentUser();
  if (!canRoleOpenPath(OFFICER_COLLABORATORS_PATH, user?.role)) {
    // K6: về trang chủ của CHÍNH vai ấy (một bảng `homePathForRole`) — trước đây mọi vai ngoài CTV đều về `/dashboard`.
    redirect(homePathForRole(user?.role));
  }

  // SSR prefetch: backend auto-applies officer scope (managed_by_officer_id=self)
  const initialData = await serverApi.admin.collaborators.getCollaborators({
    skip: 0,
    limit: 10,
    sort_by: "created_at",
    order: "desc",
  });

  return <OfficerCollaboratorsClient initialData={initialData} />;
}

export default function OfficerCollaboratorsPage() {
  return (
    <Suspense fallback={<CollaboratorsLoading />}>
      <PageContent />
    </Suspense>
  );
}
