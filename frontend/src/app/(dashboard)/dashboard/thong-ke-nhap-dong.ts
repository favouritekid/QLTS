export async function layDong(cookie: string) {
  const { getCachedUserStatistics: g } = await import("@/lib/api/cached-data");
  return g(cookie);
}
