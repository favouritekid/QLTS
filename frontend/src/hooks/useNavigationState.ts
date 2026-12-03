// src/hooks/useNavigationState.ts
/**
 * Custom hook for managing navigation group collapse state
 * Persists state in localStorage for better UX
 */
import { useState, useCallback, useEffect, useRef } from "react";

const STORAGE_KEY = "navigation-collapsed-groups";
// ✅ VERSIONING: Increment when storage schema changes
// v2 (commit B menu 03-12, L6): khoá lưu là TÊN nhóm — 12 nhóm mới tên tiếng Việt ⇒ dọn khoá tên cũ (mọi nhóm mở lại một lần).
const STORAGE_VERSION = 2;

interface VersionedStorage {
  version: number;
  data: string[];
}

/**
 * Hook return type
 */
interface UseNavigationStateReturn {
  /**
   * Check if a group is collapsed
   */
  isCollapsed: (groupTitle: string) => boolean;
  /**
   * Toggle collapse state of a group
   */
  toggleGroup: (groupTitle: string) => void;
  /**
   * Collapse a specific group
   */
  collapseGroup: (groupTitle: string) => void;
  /**
   * Expand a specific group
   */
  expandGroup: (groupTitle: string) => void;
  /**
   * Collapse all groups
   */
  collapseAll: () => void;
  /**
   * Expand all groups
   */
  expandAll: () => void;
}

/**
 * Load collapsed groups from localStorage (with versioning)
 */
function loadCollapsedGroups(): Set<string> {
  if (typeof window === "undefined") return new Set();

  try {
    const stored = localStorage.getItem(STORAGE_KEY);
    if (stored) {
      const parsed = JSON.parse(stored);

      // ✅ VERSIONING: Check version and reset if mismatched
      if (parsed?.version !== STORAGE_VERSION) {
        localStorage.removeItem(STORAGE_KEY);
        return new Set();
      }

      return new Set(Array.isArray(parsed.data) ? parsed.data : []);
    }
  } catch (error) {
    console.warn("Failed to load navigation state from localStorage:", error);
    localStorage.removeItem(STORAGE_KEY);
  }

  return new Set();
}

/**
 * Save collapsed groups to localStorage (with versioning)
 */
function saveCollapsedGroups(collapsedGroups: Set<string>): void {
  if (typeof window === "undefined") return;

  try {
    // ✅ VERSIONING: Store with version for schema compatibility
    const versioned: VersionedStorage = {
      version: STORAGE_VERSION,
      data: Array.from(collapsedGroups),
    };
    localStorage.setItem(STORAGE_KEY, JSON.stringify(versioned));
  } catch (error) {
    console.warn("Failed to save navigation state to localStorage:", error);
  }
}

/**
 * Custom hook that manages navigation group collapse state
 * with localStorage persistence
 *
 * Features:
 * - Persistent state across page refreshes
 * - Per-group collapse/expand
 * - Bulk collapse/expand all
 * - SSR-safe (no hydration errors)
 *
 * @returns {UseNavigationStateReturn} Navigation state management functions
 *
 * @example
 * const { isCollapsed, toggleGroup } = useNavigationState();
 *
 * <button onClick={() => toggleGroup("System")}>
 *   Toggle System Group
 * </button>
 *
 * {!isCollapsed("System") && <SystemItems />}
 */
export function useNavigationState(): UseNavigationStateReturn {
  // Initialize state from localStorage (client-side only)
  // Use lazy initialization to load from localStorage without useEffect
  const [collapsedGroups, setCollapsedGroups] = useState<Set<string>>(() => {
    // During SSR, return empty set to avoid hydration mismatch
    if (typeof window === 'undefined') return new Set();
    return loadCollapsedGroups();
  });
  // Use ref for hydration flag to avoid unnecessary re-renders
  const isHydratedRef = useRef(false);

  // Mark as hydrated on mount
  useEffect(() => {
    isHydratedRef.current = true;
  }, []);

  // Save to localStorage whenever state changes
  useEffect(() => {
    if (isHydratedRef.current) {
      saveCollapsedGroups(collapsedGroups);
    }
  }, [collapsedGroups]);

  /**
   * Check if a group is collapsed
   */
  const isCollapsed = useCallback(
    (groupTitle: string): boolean => {
      // During SSR or before hydration, default to expanded
      if (!isHydratedRef.current) return false;
      return collapsedGroups.has(groupTitle);
    },
    [collapsedGroups]
  );

  /**
   * Toggle collapse state of a group
   */
  const toggleGroup = useCallback((groupTitle: string): void => {
    setCollapsedGroups((prev) => {
      const next = new Set(prev);
      if (next.has(groupTitle)) {
        next.delete(groupTitle);
      } else {
        next.add(groupTitle);
      }
      return next;
    });
  }, []);

  /**
   * Collapse a specific group
   */
  const collapseGroup = useCallback((groupTitle: string): void => {
    setCollapsedGroups((prev) => {
      const next = new Set(prev);
      next.add(groupTitle);
      return next;
    });
  }, []);

  /**
   * Expand a specific group
   */
  const expandGroup = useCallback((groupTitle: string): void => {
    setCollapsedGroups((prev) => {
      const next = new Set(prev);
      next.delete(groupTitle);
      return next;
    });
  }, []);

  /**
   * Collapse all groups
   */
  const collapseAll = useCallback((): void => {
    // This would need access to all group titles
    // For now, just clear the set (which means expand all)
    // To properly implement, we'd need to pass available groups
    console.warn("collapseAll not fully implemented - needs group titles");
  }, []);

  /**
   * Expand all groups
   */
  const expandAll = useCallback((): void => {
    setCollapsedGroups(new Set());
  }, []);

  return {
    isCollapsed,
    toggleGroup,
    collapseGroup,
    expandGroup,
    collapseAll,
    expandAll,
  };
}
