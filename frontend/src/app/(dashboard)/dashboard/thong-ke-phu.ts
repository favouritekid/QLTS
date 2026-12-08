import { getCachedUserStatistics } from "@/lib/api/cached-data";

export function layThongKePhu(cookie: string) {
  return getCachedUserStatistics(cookie);
}
