import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";

import { ActionableLists } from "./ActionableLists";

describe("Lịch hôm nay — phương thức Zalo", () => {
  it('in "Zalo", không in mã thô', () => {
    render(
      <ActionableLists
        lists={{
          high_score: [],
          stale: [],
          upcoming: [
            { id: 1, lead_id: 1, lead_name: "Nguyễn Văn Thử", consultation_date: "2030-03-05T03:00:00Z", method: "zalo", notes: null },
          ],
        }}
      />,
    );
    expect(screen.getByText("Zalo")).toBeInTheDocument();
    expect(screen.queryByText("zalo")).toBeNull();
  });
});
