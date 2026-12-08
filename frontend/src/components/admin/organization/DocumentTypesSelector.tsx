// =====================================================================
// DOCUMENT TYPES SELECTOR COMPONENT
// File: components/admin/organization/DocumentTypesSelector.tsx
// =====================================================================

"use client";

import { useState } from "react";
import { Check, ChevronsUpDown, Plus, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Command,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
} from "@/components/ui/command";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { cn } from "@/lib/utils";
import { useDocumentTypes } from "@/hooks/useOrganization";

// =====================================================================
// TYPES
// =====================================================================

interface RequiredDocument {
  code: string;
  label: string;
}

interface DocumentTypesSelectorProps {
  value: RequiredDocument[];
  onChange: (documents: RequiredDocument[]) => void;
  disabled?: boolean;
}

// =====================================================================
// MAIN COMPONENT
// =====================================================================

export function DocumentTypesSelector({
  value = [],
  onChange,
  disabled = false,
}: DocumentTypesSelectorProps) {
  const [open, setOpen] = useState(false);

  // Fetch available document types
  const { data: documentTypes = [], isLoading } = useDocumentTypes(true);

  // Get codes of already selected documents
  const selectedCodes = value.map((doc) => doc.code);

  // Handle adding a document
  const handleAddDocument = (code: string, name: string) => {
    // Check if already selected
    if (selectedCodes.includes(code)) return;

    // Add new document
    onChange([...value, { code, label: name }]);
    setOpen(false);
  };

  // Handle removing a document
  const handleRemoveDocument = (code: string) => {
    onChange(value.filter((doc) => doc.code !== code));
  };

  return (
    <div className="space-y-2">
      {/* Popover to add documents */}
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger asChild>
          <Button
            variant="outline"
            size="sm"
            role="combobox"
            aria-expanded={open}
            disabled={disabled || isLoading}
            className="w-full justify-between"
          >
            <span className="flex items-center gap-2">
              <Plus className="h-4 w-4" />
              {isLoading ? "Đang tải…" : "Thêm hồ sơ bắt buộc"}
            </span>
            <ChevronsUpDown className="ml-2 h-4 w-4 shrink-0 opacity-50" />
          </Button>
        </PopoverTrigger>
        <PopoverContent className="w-[400px] p-0" align="start">
          <Command>
            <CommandInput placeholder="Tìm kiếm loại hồ sơ..." />
            {/* `CommandList` BẮT BUỘC (lượt 6): cmdk 1.1.1 `getValidItems()` chỉ tìm mục trong vùng do `Command.List` gắn ref;
                thiếu nó thì mũi tên / Enter không chọn được mục nào (chỉ chuột). MỘT vùng cuộn = `CommandList`
                (thay cho `max-h-64 overflow-y-auto` cũ trên `CommandGroup`). */}
            <CommandList className="max-h-64">
              <CommandEmpty>Không tìm thấy loại hồ sơ nào.</CommandEmpty>
              <CommandGroup>
                {documentTypes.length === 0 ? (
                  <div className="p-2 text-center text-sm text-muted-foreground">
                    Chưa có loại hồ sơ nào.
                  </div>
                ) : (
                  documentTypes.map((docType) => {
                    const isSelected = selectedCodes.includes(docType.code);

                    return (
                      <CommandItem
                        key={docType.id}
                        value={`${docType.code} ${docType.name}`}
                        onSelect={() => {
                          if (!isSelected) {
                            handleAddDocument(docType.code, docType.name);
                          }
                        }}
                        disabled={isSelected}
                        className={cn(
                          "flex cursor-pointer items-center gap-2",
                          isSelected && "cursor-not-allowed opacity-50"
                        )}
                      >
                        <Check className={cn("h-4 w-4 shrink-0", isSelected ? "opacity-100" : "opacity-0")} />
                        <div className="min-w-0 flex-1">
                          <div className="font-medium">{docType.name}</div>
                          <div className="text-muted-foreground text-xs">Mã: {docType.code}</div>
                          {docType.description && (
                            <div className="text-muted-foreground truncate text-xs">{docType.description}</div>
                          )}
                        </div>
                      </CommandItem>
                    );
                  })
                )}
              </CommandGroup>
            </CommandList>
          </Command>
        </PopoverContent>
      </Popover>

      <Command>
        <CommandGroup>
          <CommandItem value="them-nhanh" onSelect={() => setOpen(false)}>
            Thêm nhanh
          </CommandItem>
        </CommandGroup>
      </Command>

      {/* Display selected documents */}
      {value.length === 0 ? (
        <div className="text-muted-foreground rounded border border-dashed py-3 text-center text-xs">
          Chưa có hồ sơ bắt buộc. Nhấn &quot;Thêm hồ sơ bắt buộc&quot; để chọn.
        </div>
      ) : (
        <div className="space-y-3">
          {value.map((doc) => {
            // Find full document info
            const docType = documentTypes.find((dt) => dt.code === doc.code);

            return (
              <div
                key={doc.code}
                className="bg-muted/30 flex items-start justify-between gap-2 rounded-md border p-3 transition-colors"
              >
                <div className="min-w-0 flex-1">
                  <div className="truncate text-sm font-medium">{doc.label}</div>
                  {docType?.description && (
                    <div className="text-muted-foreground truncate text-xs">
                      {docType.description}
                    </div>
                  )}
                </div>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={() => handleRemoveDocument(doc.code)}
                  disabled={disabled}
                  className="text-destructive hover:text-destructive hover:bg-destructive/10 h-7 w-7 shrink-0 p-0"
                  aria-label="Xóa"
                >
                  <X className="h-4 w-4" />
                </Button>
              </div>
            );
          })}
        </div>
      )}

      {/* Summary */}
      {value.length > 0 && (
        <div className="text-muted-foreground text-xs">
          Đã chọn {value.length} loại hồ sơ bắt buộc
        </div>
      )}
    </div>
  );
}
