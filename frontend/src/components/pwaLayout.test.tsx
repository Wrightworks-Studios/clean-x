import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { LightboxModal } from "./LightboxModal";
import { MobileNav } from "./MobileNav";
import { ProfileModal } from "./ProfileModal";
import { ThreadModal } from "./ThreadModal";

const noop = () => {};
const noopAsync = async () => {};
const emptyLocalPrefs = {
  filterPromoted: true,
  excludedLangs: [],
  mutedHandles: [],
  mutedKeywords: [],
};

describe("iOS standalone PWA safe-area & navigation layout", () => {
  it("renders ThreadModal with a pinned non-scrolling safe-area top bar, 44px Back button, and isolated scroll body", () => {
    const html = renderToStaticMarkup(
      <ThreadModal
        tweetId="1234567890"
        filters={[]}
        localPrefs={emptyLocalPrefs}
        filterComments={true}
        infiniteScroll={true}
        defaultPeekMode="clean"
        threadScoreEvent={null}
        onToggleFilterComments={noopAsync}
        onClose={noop}
        onOpenAuthor={noop}
        onOpenSearch={noop}
        onOpenImage={noop}
      />
    );

    expect(html).toContain("h-[100dvh]");
    expect(html).toContain("shrink-0 z-30 xc-header xc-safe-top");
    expect(html).toContain('aria-label="Back to timeline"');
    expect(html).toContain("min-h-[44px] min-w-[44px]");
    expect(html).toContain(">Post</span>");
    expect(html).toContain("flex-1 min-h-0 overflow-y-auto overscroll-contain xc-ios-scroll xc-pb-mobile-nav");
  });

  it("renders ProfileModal with a pinned safe-area top bar, 44px Back button, and isolated scroll body", () => {
    const html = renderToStaticMarkup(
      <ProfileModal
        handle="karpathy"
        filters={[]}
        localPrefs={emptyLocalPrefs}
        infiniteScroll={true}
        onClose={noop}
        onOpenThread={noop}
        onOpenSearch={noop}
        onOpenImage={noop}
      />
    );

    expect(html).toContain("h-[100dvh]");
    expect(html).toContain("shrink-0 z-30 xc-header xc-safe-top");
    expect(html).toContain('aria-label="Back from profile"');
    expect(html).toContain("min-h-[44px] min-w-[44px]");
    expect(html).toContain("flex-1 min-h-0 overflow-y-auto overscroll-contain xc-ios-scroll xc-pb-mobile-nav");
  });

  it("keeps MobileNav above Thread/Profile overlays with bottom safe-area inset and 44px touch targets", () => {
    const html = renderToStaticMarkup(
      <MobileNav activeSection="home" onSelect={noop} onOpenFilterSheet={noop} />
    );

    expect(html).toContain("z-50");
    expect(html).toContain("xc-safe-bottom-nav");
    expect(html).toContain("min-h-[44px] min-w-[44px]");
    expect(html).toContain(">Home</span>");
    expect(html).toContain(">Digest</span>");
    expect(html).toContain(">Filters</span>");
  });

  it("offsets LightboxModal close button below the iOS safe-area top inset", () => {
    const html = renderToStaticMarkup(
      <LightboxModal
        images={["https://pbs.twimg.com/media/example.jpg"]}
        index={0}
        onClose={noop}
        onNavigate={noop}
      />
    );

    expect(html).toContain("z-[60]");
    expect(html).toContain("top-[calc(1rem+var(--xc-safe-top))]");
    expect(html).toContain("min-w-[44px] min-h-[44px]");
  });
});
