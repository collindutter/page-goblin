/**
 * Date-and-time picker for deadline fields.
 *
 * Inputs marked data-datetime-picker are datetime-local inputs. When flatpickr is on the page
 * they get the app's own calendar with a time row (the same picker as the meeting dates field)
 * instead of the phone's native input. The submitted value keeps the datetime-local format
 * (YYYY-MM-DDTHH:MM), so the server reads it exactly as before; without flatpickr the native
 * input still works.
 *
 * Datastar morphs some of these forms in place after a save, which drops flatpickr's extra
 * input. A MutationObserver sets the picker up again whenever that happens.
 */
(function () {
    'use strict';

    const SELECTOR = 'input[data-datetime-picker]';

    function isLive(input) {
        const picker = input._flatpickr;
        return Boolean(picker && picker.altInput && picker.altInput.isConnected && input.type === 'hidden');
    }

    function setUp(input) {
        if (typeof window.flatpickr !== 'function' || isLive(input)) return;
        if (input._flatpickr) {
            try { input._flatpickr.destroy(); } catch (_) { /* already torn down by a morph */ }
        }
        window.flatpickr(input, {
            enableTime: true,
            dateFormat: 'Y-m-d\\TH:i',
            altInput: true,
            altFormat: 'M j, Y h:i K',
            // Keep flatpickr's own calendar on phones instead of handing back to the native input
            disableMobile: true,
            onReady: function (_dates, _str, picker) {
                picker.altInput.id = input.id ? input.id + '-picker' : '';
                if (input.id) {
                    const label = document.querySelector('label[for="' + input.id + '"]');
                    if (label) label.htmlFor = picker.altInput.id;
                }
                picker.altInput.required = input.required;
            },
        });
    }

    function setUpAll(root) {
        (root || document).querySelectorAll(SELECTOR).forEach(setUp);
    }

    let queued = false;
    function onMutation() {
        if (queued) return;
        queued = true;
        requestAnimationFrame(function () {
            queued = false;
            setUpAll();
        });
    }

    function start() {
        setUpAll();
        new MutationObserver(onMutation).observe(document.body, { childList: true, subtree: true });
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', start);
    } else {
        start();
    }
})();
