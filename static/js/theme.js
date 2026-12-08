(() => {
    const body = document.body;
    const themeToggle = document.getElementById('themeToggle');
    const sunIcon = themeToggle && themeToggle.querySelector('.theme-icon-sun');
    const moonIcon = themeToggle && themeToggle.querySelector('.theme-icon-moon');

    const applyTheme = (theme) => {
        document.documentElement.setAttribute('data-theme', theme);
        body.setAttribute('data-theme', theme);
        if (themeToggle) {
            const nextTheme = theme === 'dark' ? 'light' : 'dark';
            themeToggle.setAttribute('aria-label', `Switch to ${nextTheme} mode`);
            themeToggle.setAttribute('title', `Switch to ${nextTheme} mode`);
            sunIcon.classList.toggle('d-none', theme === 'dark');
            moonIcon.classList.toggle('d-none', theme !== 'dark');
        }
        localStorage.setItem('fermentlog-theme', theme);
    };

    const savedTheme = localStorage.getItem('fermentlog-theme');
    const prefersDark = window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches;
    const initialTheme = savedTheme || (prefersDark ? 'dark' : 'light');
    applyTheme(initialTheme);

    if (themeToggle) {
        themeToggle.addEventListener('click', () => {
            const currentTheme = body.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
            applyTheme(currentTheme);
        });
    }
})();
