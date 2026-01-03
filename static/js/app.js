// L&D Event Aggregator Frontend

document.addEventListener('DOMContentLoaded', () => {
    loadEvents();
    loadCategories();
    loadStats();
    setupEventListeners();
});

function setupEventListeners() {
    // Refresh button
    document.getElementById('refreshBtn').addEventListener('click', refreshEvents);

    // Filters
    document.getElementById('searchInput').addEventListener('input', debounce(loadEvents, 300));
    document.getElementById('sourceFilter').addEventListener('change', loadEvents);
    document.getElementById('categoryFilter').addEventListener('change', loadEvents);
    document.getElementById('freeOnlyFilter').addEventListener('change', loadEvents);
}

function debounce(func, wait) {
    let timeout;
    return function executedFunction(...args) {
        const later = () => {
            clearTimeout(timeout);
            func(...args);
        };
        clearTimeout(timeout);
        timeout = setTimeout(later, wait);
    };
}

async function loadEvents() {
    const eventsList = document.getElementById('eventsList');
    eventsList.innerHTML = '<div class="loading">Loading events...</div>';

    const params = new URLSearchParams();

    const search = document.getElementById('searchInput').value;
    const source = document.getElementById('sourceFilter').value;
    const category = document.getElementById('categoryFilter').value;
    const freeOnly = document.getElementById('freeOnlyFilter').checked;

    if (search) params.append('search', search);
    if (source) params.append('source', source);
    if (category) params.append('category', category);
    if (freeOnly) params.append('free_only', 'true');

    try {
        const response = await fetch(`/api/events?${params}`);
        const data = await response.json();

        document.getElementById('eventCount').textContent = data.count;

        if (data.events.length === 0) {
            eventsList.innerHTML = '<div class="no-events">No events found. Try adjusting your filters or refresh to fetch new events.</div>';
            return;
        }

        eventsList.innerHTML = data.events.map(event => createEventCard(event)).join('');

    } catch (error) {
        console.error('Error loading events:', error);
        eventsList.innerHTML = '<div class="no-events">Error loading events. Please try again.</div>';
    }
}

function createEventCard(event) {
    const date = formatDate(event.start_date);
    const location = event.location_name || event.location_address || (event.is_online ? 'Online' : 'TBA');
    const description = event.description || 'No description available.';

    const imageHtml = event.image_url
        ? `<img src="${event.image_url}" alt="${escapeHtml(event.title)}" class="event-image">`
        : `<div class="event-image placeholder">${getSourceIcon(event.source)}</div>`;

    const tags = [];
    tags.push(`<span class="tag tag-source">${event.source}</span>`);
    if (event.is_free) tags.push('<span class="tag tag-free">Free</span>');
    if (event.is_online) tags.push('<span class="tag tag-online">Online</span>');
    if (event.category) tags.push(`<span class="tag tag-category">${escapeHtml(event.category)}</span>`);

    return `
        <article class="event-card">
            ${imageHtml}
            <div class="event-content">
                <div class="event-meta">
                    <span class="event-date">${date}</span>
                    <span class="event-location">${escapeHtml(location)}</span>
                </div>
                <h3 class="event-title">
                    <a href="${event.url}" target="_blank" rel="noopener">${escapeHtml(event.title)}</a>
                </h3>
                <p class="event-description">${escapeHtml(description)}</p>
                <div class="event-footer">
                    <div class="event-tags">${tags.join('')}</div>
                    ${event.price ? `<span class="event-price">${escapeHtml(event.price)}</span>` : ''}
                </div>
            </div>
        </article>
    `;
}

function formatDate(dateString) {
    if (!dateString) return 'Date TBA';

    try {
        const date = new Date(dateString);
        if (isNaN(date.getTime())) return dateString;

        const options = {
            weekday: 'short',
            month: 'short',
            day: 'numeric',
            hour: 'numeric',
            minute: '2-digit'
        };
        return date.toLocaleDateString('en-US', options);
    } catch {
        return dateString;
    }
}

function getSourceIcon(source) {
    const icons = {
        'eventbrite': 'EB',
        'meetup': 'M',
        'default': 'E'
    };
    return icons[source] || icons.default;
}

function escapeHtml(text) {
    if (!text) return '';
    const div = document.createElement('div');
    div.textContent = text;
    return div.innerHTML;
}

async function loadCategories() {
    try {
        const response = await fetch('/api/categories');
        const categories = await response.json();

        const select = document.getElementById('categoryFilter');
        categories.forEach(cat => {
            const option = document.createElement('option');
            option.value = cat;
            option.textContent = cat;
            select.appendChild(option);
        });
    } catch (error) {
        console.error('Error loading categories:', error);
    }
}

async function loadStats() {
    try {
        const response = await fetch('/api/stats');
        const stats = await response.json();

        document.getElementById('totalEvents').textContent = stats.total_events;
        document.getElementById('upcomingEvents').textContent = stats.upcoming_events;

        if (stats.recent_refreshes && stats.recent_refreshes.length > 0) {
            const lastRefresh = new Date(stats.recent_refreshes[0].created_at);
            document.getElementById('lastRefresh').textContent = formatRelativeTime(lastRefresh);
        }
    } catch (error) {
        console.error('Error loading stats:', error);
    }
}

function formatRelativeTime(date) {
    const now = new Date();
    const diffMs = now - date;
    const diffMins = Math.floor(diffMs / 60000);
    const diffHours = Math.floor(diffMins / 60);
    const diffDays = Math.floor(diffHours / 24);

    if (diffMins < 1) return 'just now';
    if (diffMins < 60) return `${diffMins}m ago`;
    if (diffHours < 24) return `${diffHours}h ago`;
    return `${diffDays}d ago`;
}

async function refreshEvents() {
    const btn = document.getElementById('refreshBtn');
    const modal = document.getElementById('refreshModal');
    const status = document.getElementById('refreshStatus');

    btn.disabled = true;
    modal.classList.remove('hidden');
    status.textContent = 'Fetching from Eventbrite and Meetup...';

    try {
        const response = await fetch('/api/refresh', { method: 'POST' });
        const data = await response.json();

        const eb = data.results.eventbrite;
        const meetup = data.results.meetup;

        status.textContent = `Done! Found ${eb.found + meetup.found} events (Eventbrite: ${eb.found}, Meetup: ${meetup.found})`;

        setTimeout(() => {
            modal.classList.add('hidden');
            loadEvents();
            loadStats();
            loadCategories();
        }, 2000);

    } catch (error) {
        console.error('Error refreshing:', error);
        status.textContent = 'Error refreshing events. Please try again.';
        setTimeout(() => modal.classList.add('hidden'), 2000);
    } finally {
        btn.disabled = false;
    }
}
