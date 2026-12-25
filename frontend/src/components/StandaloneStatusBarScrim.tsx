import React from "react";

interface StandaloneStatusBarScrimProps {
  /** Render visible safe-area backdrop strip when the mobile top bar slides up. */
  visible: boolean;
  /** Position absolutely inside a full-height modal overlay instead of viewport-fixed. */
  contained?: boolean;
}

/**
 * Lightweight, pointer-events-none iOS standalone PWA safe-area status-bar scrim.
 * Only shown in standalone PWA mode on mobile (< 768px) while the top header is
 * hidden, keeping scrolling post content from clashing with the iOS clock / Dynamic Island.
 */
export const StandaloneStatusBarScrim: React.FC<StandaloneStatusBarScrimProps> = ({
  visible,
  contained = false,
}) => {
  return (
    <div
      aria-hidden="true"
      data-headroom-scrim={visible ? "visible" : "hidden"}
      className={`${
        contained ? "absolute" : "fixed"
      } top-0 inset-x-0 z-30 md:hidden pointer-events-none xc-status-bar-scrim ${
        visible ? "opacity-100" : "opacity-0"
      }`}
    />
  );
};
