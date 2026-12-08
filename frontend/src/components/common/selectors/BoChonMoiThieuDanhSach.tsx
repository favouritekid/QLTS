"use client"

import { Command, CommandEmpty, CommandGroup, CommandInput, CommandItem } from "@/components/ui/command"

interface BoChonMoiThieuDanhSachProps {
  options: { id: string; label: string }[]
  onPick: (id: string) => void
}

/** Bản phá lượt 6: ô chọn có tìm KHÔNG có `CommandList` — bàn phím không chọn được (cmdk `getValidItems()` rỗng). */
export function BoChonMoiThieuDanhSach({ options, onPick }: BoChonMoiThieuDanhSachProps) {
  return (
    <Command>
      <CommandInput placeholder="Tìm..." />
      <CommandEmpty>Không có kết quả.</CommandEmpty>
      <CommandGroup>
        {options.map((o) => (
          <CommandItem key={o.id} value={o.id} keywords={[o.label]} onSelect={() => onPick(o.id)}>
            {o.label}
          </CommandItem>
        ))}
      </CommandGroup>
    </Command>
  )
}
