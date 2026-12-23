// PageGoblin Wrapped: share a recap picture with the phone's share sheet (#557).
//
// The picture is drawn on the server (a PNG sized for stories). Each Share button carries its
// URL and file name. The picture is fetched when its slide comes up, so a tap can open the share
// sheet straight away: iPhone Safari only allows the share sheet during the tap itself, not after
// a slow download. Where files can't be shared (most desktops), the picture downloads instead.
//
// It also tells PostHog when the recap opens and what each Share tap did, with the club, year and
// card, so shares show up as their own events instead of anonymous button clicks:
//   wrapped_opened          the recap loaded
//   wrapped_share_tapped    a Share button was tapped (card: "club" or "you")
//   wrapped_share_finished  how that tap ended, once per tap:
//                           method share_sheet / download / picture_page,
//                           outcome completed / cancelled / failed
// Events go out at once by beacon: on iPhone the page is paused while the share sheet is open, and
// a batched event can wait until the next page, or be lost if the tab is closed.
(() => {
  const pending = new Map();
  const ready = new Map();

  function recapDetails() {
    const recap = document.querySelector(".pg-wrapped");
    if (!recap) return {};
    const { wrappedClubId, wrappedClub, wrappedYear } = recap.dataset;
    return { club_id: wrappedClubId, club_name: wrappedClub, year: Number(wrappedYear) };
  }

  // PostHog loads as a module after this script, so hold an event until it's ready.
  // With PostHog turned off nothing is sent.
  function track(event, properties) {
    const send = () => {
      window.posthog?.capture(
        event,
        { ...recapDetails(), ...properties },
        { send_instantly: true, transport: "sendBeacon" },
      );
    };
    if (window.posthog) send();
    else window.addEventListener("pg:posthog-ready", send, { once: true });
  }

  function finished(card, method, outcome, extra = {}) {
    track("wrapped_share_finished", { card, method, outcome, ...extra });
  }

  function load(url) {
    if (!pending.has(url)) {
      const request = fetch(url, { credentials: "same-origin" })
        .then((response) => {
          if (!response.ok) throw new Error(`Picture failed: ${response.status}`);
          return response.blob();
        })
        .then((blob) => {
          ready.set(url, blob);
          return blob;
        })
        .catch((error) => {
          pending.delete(url);
          throw error;
        });
      pending.set(url, request);
    }
    return pending.get(url);
  }

  function download(blob, name) {
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = name;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(link.href), 10000);
  }

  function shareOrDownload(blob, name, url, card) {
    const file = new File([blob], name, { type: "image/png" });
    if (navigator.canShare && navigator.canShare({ files: [file] })) {
      navigator
        .share({ files: [file] })
        .then(() => finished(card, "share_sheet", "completed"))
        .catch((error) => {
          // Closing the share sheet is fine; anything else falls back to the picture itself,
          // which can be saved with a long press.
          if (error.name === "AbortError") {
            finished(card, "share_sheet", "cancelled");
            return;
          }
          finished(card, "picture_page", "failed", { error: error.name || "Error" });
          window.location.href = url;
        });
      return;
    }
    download(blob, name);
    finished(card, "download", "completed");
  }

  window.pgWrappedPrefetch = (url) => {
    load(url).catch(() => {});
  };

  window.pgWrappedShare = (button) => {
    const { shareUrl: url, shareName: name, shareCard: card } = button.dataset;
    const blob = ready.get(url);
    track("wrapped_share_tapped", { card, picture_ready: Boolean(blob) });
    if (blob) {
      shareOrDownload(blob, name, url, card);
      return;
    }
    button.setAttribute("aria-busy", "true");
    load(url)
      .then((loaded) => shareOrDownload(loaded, name, url, card))
      .catch(() => {
        finished(card, "picture_page", "failed", { error: "picture_not_loaded" });
        window.location.href = url;
      })
      .finally(() => button.removeAttribute("aria-busy"));
  };

  if (document.querySelector(".pg-wrapped")) track("wrapped_opened", {});
})();
