/**
 * PWA Install Manager
 * Handles beforeinstallprompt capture and install UI coordination
 */
(function () {
    'use strict';

    // Store the deferred prompt for later use
    let deferredPrompt = null;

    const PWAInstall = {
        /**
         * Check if running as installed PWA (standalone mode)
         */
        isInstalled() {
            return (
                window.navigator.standalone === true ||
                window.matchMedia('(display-mode: standalone)').matches
            );
        },

        /**
         * Check if mobile device
         */
        isMobile() {
            return (
                /Android|webOS|iPhone|iPad|iPod|BlackBerry|IEMobile|Opera Mini/i.test(
                    navigator.userAgent
                ) || window.innerWidth <= 768
            );
        },

        /**
         * Check if iOS device (needs manual install instructions)
         */
        isIOS() {
            return /iPad|iPhone|iPod/.test(navigator.userAgent) && !window.MSStream;
        },

        /**
         * Check if banner should be shown
         */
        canShowBanner() {
            return (
                this.isMobile() &&
                !this.isInstalled() &&
                !localStorage.getItem('pwa_banner_dismissed')
            );
        },

        /**
         * Dismiss the banner and store preference
         */
        dismissBanner() {
            localStorage.setItem('pwa_banner_dismissed', 'true');
            localStorage.setItem('pwa_banner_dismissed_at', new Date().toISOString());
        },

        /**
         * Check if we have a deferred prompt available
         */
        hasDeferredPrompt() {
            return deferredPrompt !== null;
        },

        /**
         * Trigger the native install prompt (Android/Chrome)
         * @returns {Promise<boolean>} Whether the user accepted
         */
        async triggerInstall() {
            if (!deferredPrompt) return false;

            deferredPrompt.prompt();
            const { outcome } = await deferredPrompt.userChoice;
            deferredPrompt = null;

            return outcome === 'accepted';
        },
    };

    // Capture beforeinstallprompt event (Android/Chrome)
    window.addEventListener('beforeinstallprompt', (e) => {
        e.preventDefault();
        deferredPrompt = e;

        // Dispatch custom event for UI components to react
        window.dispatchEvent(new CustomEvent('pwa-install-available'));
    });

    // Handle successful installation
    window.addEventListener('appinstalled', () => {
        deferredPrompt = null;

        // Hide any install UI
        window.dispatchEvent(new CustomEvent('pwa-installed'));
    });

    // Expose globally for use by templates
    window.PWAInstall = PWAInstall;
})();
