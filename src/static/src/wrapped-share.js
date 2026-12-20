// PageGoblin Wrapped: share a recap picture with the phone's share sheet (#557).
//
// The picture is drawn on the server (a PNG sized for stories). Each Share button carries its
// URL and file name. The picture is fetched when its slide comes up, so a tap can open the share
// sheet straight away: iPhone Safari only allows the share sheet during the tap itself, not after
// a slow download. Where files can't be shared (most desktops), the picture downloads instead.
(() => {
  const pending = new Map();
  const ready = new Map();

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

  function shareOrDownload(blob, name, url) {
    const file = new File([blob], name, { type: "image/png" });
    if (navigator.canShare && navigator.canShare({ files: [file] })) {
      navigator.share({ files: [file] }).catch((error) => {
        // Closing the share sheet is fine; anything else falls back to the picture itself,
        // which can be saved with a long press.
        if (error.name !== "AbortError") window.location.href = url;
      });
      return;
    }
    download(blob, name);
  }

  window.pgWrappedPrefetch = (url) => {
    load(url).catch(() => {});
  };

  window.pgWrappedShare = (button) => {
    const { shareUrl: url, shareName: name } = button.dataset;
    const blob = ready.get(url);
    if (blob) {
      shareOrDownload(blob, name, url);
      return;
    }
    button.setAttribute("aria-busy", "true");
    load(url)
      .then((loaded) => shareOrDownload(loaded, name, url))
      .catch(() => {
        window.location.href = url;
      })
      .finally(() => button.removeAttribute("aria-busy"));
  };
})();
