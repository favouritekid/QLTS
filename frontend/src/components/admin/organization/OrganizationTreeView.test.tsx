import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";

import { OrganizationTreeClient } from "@/app/(dashboard)/admin/organization-tree/_components/OrganizationTreeClient";

// Dữ liệu mang đúng tên trường của lược đồ máy chủ `OrganizationTreeNodeWithAggregation`.
const tree = vi.hoisted(() => {
  const stats = (direct_majors: number, total_majors: number) => ({
    direct_majors,
    total_majors,
    total_admission_quota: null,
    avg_tuition_fee: null,
    min_tuition_fee: null,
    max_tuition_fee: null,
  });
  const node = (id: number, name: string, direct: number, total: number, children: unknown[] = []) => ({
    id,
    name,
    type: "Khoa",
    parent_id: null,
    is_active: true,
    majors: [],
    stats: stats(direct, total),
    children,
  });
  return { data: [node(1, "Khoa A", 2, 5, [node(2, "Bộ môn B", 3, 3)])], isLoading: false, error: null };
});

vi.mock("@/hooks/useOrganization", () => ({ useOrganizationTreeWithAggregation: () => tree }));
vi.mock("@/components/admin/organization/UserAssignmentDialog", () => ({ UserAssignmentDialog: () => null }));

const valueAfter = (label: string) => screen.getByText(label).nextElementSibling;

describe("Cây đơn vị — số ngành", () => {
  it("thống kê tổng và từng đơn vị hiện đúng số, không có NaN", () => {
    const { container } = render(<OrganizationTreeClient />);
    expect(valueAfter("Tổng ngành học")).toHaveTextContent(/^5$/);
    expect(screen.getByText("2 chương trình")).toBeInTheDocument();
    expect(screen.getByText("5 chương trình (tổng)")).toBeInTheDocument();
    expect(container).not.toHaveTextContent("NaN");
  });

  it("phần chi tiết đơn vị được chọn có đủ hai ô số", () => {
    render(<OrganizationTreeClient />);
    fireEvent.click(screen.getByRole("button", { name: "Khoa A" }));
    expect(valueAfter("Số chương trình trực thuộc:")).toHaveTextContent(/^2$/);
    expect(valueAfter("Tổng số chương trình (bao gồm con):")).toHaveTextContent(/^5$/);
  });
});
