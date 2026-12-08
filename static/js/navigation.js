(() => {
    const SKELETON_DELAY_MS = 80;
    const progressBar = document.getElementById('navProgressBar');
    const pageContent = document.getElementById('pageContent');
    const pageSkeleton = document.getElementById('pageSkeleton');
    const prefetchedUrls = new Set();

    let skeletonTimer = null;

    const getSkeletonTemplateId = (pathname) => {
        if (
            pathname === '/' ||
            pathname.startsWith('/dashboard/') ||
            pathname.startsWith('/batches/reports')
        ) {
            return 'skel-dashboard';
        }
        if (
            pathname === '/batches/' ||
            pathname.startsWith('/batches/tasks') ||
            pathname.startsWith('/batches/categories')
        ) {
            return 'skel-list';
        }
        return 'skel-detail';
    };

    const startProgressBar = () => {
        if (!progressBar) return;
        progressBar.classList.remove('is-loading');
        void progressBar.offsetWidth;
        progressBar.classList.add('is-loading');
    };

    const showSkeletonForPath = (pathname) => {
        if (!pageContent || !pageSkeleton) return;
        const tplId = getSkeletonTemplateId(pathname);
        const tpl = document.getElementById(tplId);
        if (!tpl) return;
        pageSkeleton.replaceChildren(tpl.content.cloneNode(true));
        pageContent.classList.add('d-none');
        pageSkeleton.classList.remove('d-none');
    };

    const resetNavigationState = () => {
        if (skeletonTimer) {
            window.clearTimeout(skeletonTimer);
            skeletonTimer = null;
        }
        if (progressBar) {
            progressBar.classList.remove('is-loading');
        }
        if (pageSkeleton) {
            pageSkeleton.classList.add('d-none');
            pageSkeleton.replaceChildren();
        }
        if (pageContent) {
            pageContent.classList.remove('d-none');
        }
        document.querySelectorAll('form[data-submitting="1"]').forEach((form) => {
            delete form.dataset.submitting;
        });
        document.querySelectorAll('[data-original-html]').forEach((btn) => {
            btn.innerHTML = btn.dataset.originalHtml;
            delete btn.dataset.originalHtml;
            btn.disabled = false;
            btn.classList.remove('btn-loading');
        });
    };

    const isEligibleInternalLink = (link, event) => {
        if (!link) return false;
        if (event.defaultPrevented || event.button !== 0) return false;
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return false;
        if (link.hasAttribute('download') || link.hasAttribute('data-no-skeleton')) return false;
        const target = (link.getAttribute('target') || '').toLowerCase();
        if (target && target !== '_self') return false;
        const rawHref = link.getAttribute('href');
        if (!rawHref || rawHref.startsWith('#') || rawHref.startsWith('mailto:') || rawHref.startsWith('tel:') || rawHref.startsWith('javascript:')) {
            return false;
        }
        let dest;
        try {
            dest = new URL(link.href, window.location.href);
        } catch {
            return false;
        }
        if (dest.origin !== window.location.origin) return false;
        if (dest.pathname === window.location.pathname && dest.search === window.location.search && dest.hash) {
            return false;
        }
        return true;
    };

    document.addEventListener('click', (event) => {
        const link = event.target.closest('a[href]');
        if (!isEligibleInternalLink(link, event)) return;
        const dest = new URL(link.href, window.location.href);
        startProgressBar();
        if (skeletonTimer) window.clearTimeout(skeletonTimer);
        skeletonTimer = window.setTimeout(() => {
            showSkeletonForPath(dest.pathname);
        }, SKELETON_DELAY_MS);
    });

    const prefetchLink = (link) => {
        if (!link || !link.hasAttribute('data-prefetch')) return;
        const conn = navigator.connection;
        if (conn && conn.saveData) return;
        let dest;
        try {
            dest = new URL(link.href, window.location.href);
        } catch {
            return;
        }
        if (dest.origin !== window.location.origin) return;
        if (dest.href === window.location.href || prefetchedUrls.has(dest.href)) return;
        prefetchedUrls.add(dest.href);
        const hint = document.createElement('link');
        hint.rel = 'prefetch';
        hint.href = dest.href;
        hint.as = 'document';
        document.head.appendChild(hint);
    };

    document.addEventListener(
        'pointerenter',
        (event) => {
            const link = event.target.closest && event.target.closest('a[data-prefetch]');
            if (link) prefetchLink(link);
        },
        true
    );

    document.addEventListener('submit', (event) => {
        const form = event.target;
        if (!(form instanceof HTMLFormElement)) return;
        if (form.hasAttribute('data-no-loading')) return;
        const method = (form.getAttribute('method') || 'get').toLowerCase();
        if (method === 'post' && form.dataset.submitting === '1') {
            event.preventDefault();
            return;
        }
        startProgressBar();
        if (method !== 'post') return;

        form.dataset.submitting = '1';
        const submitter =
            (event.submitter instanceof HTMLElement ? event.submitter : null) ||
            form.querySelector('button[type="submit"], input[type="submit"]');

        if (submitter && submitter.tagName === 'BUTTON') {
            if (!submitter.dataset.originalHtml) {
                submitter.dataset.originalHtml = submitter.innerHTML;
            }
            const loadingText = submitter.dataset.loadingText || 'Working...';
            submitter.classList.add('btn-loading');
            submitter.textContent = loadingText;
            window.setTimeout(() => {
                submitter.disabled = true;
            }, 0);
        }
    });

    window.addEventListener('pageshow', resetNavigationState);
})();
