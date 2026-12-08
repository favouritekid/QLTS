/**
 * Cached Data Functions for Next.js 16
 * 
 * ✅ Uses `use cache` directive for data that changes infrequently
 * This allows Next.js to cache the result at build time and revalidate
 * based on cacheLife settings.
 * 
 * Usage:
 * - Import these functions in Server Components
 * - Data is cached and served instantly on subsequent requests
 * - Use revalidateTag() to manually invalidate when data changes
 * 
 * @see https://nextjs.org/docs/app/api-reference/directives/use-cache
 *
 * Bốn hàm cache khác (`getCachedPipelineStats`, `getCachedOrganizationTree`, `getCachedPipelineStages`, `getCachedConsultationStatuses`) đã XOÁ
 * (owner 08-12-2026, quyết định 3): không có nơi gọi nào trong toàn kho; các trang tương ứng gọi thẳng `serverApi`. Chỉ
 * `app/(dashboard)/dashboard/page.tsx` được dùng `getCachedUserStatistics` (khoá ở `cached-data.thong-ke-nguoi-dung.static.test.ts`).
 */

import { cacheLife, cacheTag } from 'next/cache';
import { serverApi } from './server';
import type { UserStatistics } from '@/types/api.types';


/**
 * Get cached user statistics for admin dashboard
 * 
 * Cache strategy: 5 minutes (statistics change infrequently)
 * Revalidate tag: 'user-statistics'
 */
export async function getCachedUserStatistics(cookieHeader?: string): Promise<UserStatistics> {
  'use cache';
  cacheLife('minutes'); // 5 minutes default
  cacheTag('user-statistics');
  
  return serverApi.admin.users.getStatistics(cookieHeader);
}
