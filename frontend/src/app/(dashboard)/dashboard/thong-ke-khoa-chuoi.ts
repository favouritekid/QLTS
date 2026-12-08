import * as cd from "@/lib/api/cached-data";

export function layKhoaChuoi(cookie: string) {
  return cd["getCachedUserStatistics"](cookie);
}
