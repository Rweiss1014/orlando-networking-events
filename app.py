"""
L&D Event Aggregator for Orlando
Pulls networking and learning events from Eventbrite, Meetup, and other sources
"""

import os
import sqlite3
import hashlib
import requests
from datetime import datetime, timedelta
from flask import Flask, render_template, jsonify, request
from bs4 import BeautifulSoup
import json
import re
from apscheduler.schedulers.background import BackgroundScheduler
import atexit

app = Flask(__name__)

# Configuration
# Use /data for Render persistent disk, fallback to local for development
DATA_DIR = os.environ.get('DATA_DIR', os.path.dirname(__file__))
DATABASE = os.path.join(DATA_DIR, 'events.db')
EVENTBRITE_API_KEY = os.environ.get('EVENTBRITE_API_KEY', '')
LOCATION = 'Orlando, FL'
SEARCH_KEYWORDS = [
    'learning and development',
    'L&D',
    'talent development',
    'HR networking',
    'professional development',
    'leadership training',
    'training and development',
    'human resources networking',
    'business networking',
    'professional networking'
]

# User agent for web requests
HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
}


def get_db():
    """Get database connection"""
    conn = sqlite3.connect(DATABASE)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    """Initialize database schema"""
    conn = get_db()
    conn.executescript('''
        CREATE TABLE IF NOT EXISTS events (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            description TEXT,
            start_date TEXT,
            end_date TEXT,
            location_name TEXT,
            location_address TEXT,
            url TEXT NOT NULL,
            image_url TEXT,
            source TEXT NOT NULL,
            category TEXT,
            price TEXT,
            is_free INTEGER DEFAULT 0,
            is_online INTEGER DEFAULT 0,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS refresh_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source TEXT,
            events_found INTEGER,
            events_added INTEGER,
            status TEXT,
            error_message TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );

        CREATE INDEX IF NOT EXISTS idx_events_start_date ON events(start_date);
        CREATE INDEX IF NOT EXISTS idx_events_source ON events(source);
    ''')
    conn.commit()
    conn.close()


def generate_event_id(url, title, start_date):
    """Generate unique ID for an event"""
    unique_string = f"{url}{title}{start_date}"
    return hashlib.md5(unique_string.encode()).hexdigest()


def save_event(event):
    """Save or update an event in the database"""
    conn = get_db()
    cursor = conn.cursor()

    cursor.execute('''
        INSERT OR REPLACE INTO events
        (id, title, description, start_date, end_date, location_name,
         location_address, url, image_url, source, category, price, is_free, is_online, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
    ''', (
        event['id'],
        event['title'],
        event.get('description', ''),
        event.get('start_date', ''),
        event.get('end_date', ''),
        event.get('location_name', ''),
        event.get('location_address', ''),
        event['url'],
        event.get('image_url', ''),
        event['source'],
        event.get('category', ''),
        event.get('price', ''),
        1 if event.get('is_free') else 0,
        1 if event.get('is_online') else 0
    ))

    conn.commit()
    conn.close()
    return cursor.rowcount


def log_refresh(source, events_found, events_added, status, error_message=None):
    """Log a refresh attempt"""
    conn = get_db()
    conn.execute('''
        INSERT INTO refresh_log (source, events_found, events_added, status, error_message)
        VALUES (?, ?, ?, ?, ?)
    ''', (source, events_found, events_added, status, error_message))
    conn.commit()
    conn.close()


# ============== EVENTBRITE FETCHER ==============

def fetch_eventbrite_events():
    """Fetch events from Eventbrite using their search page (no API key needed)"""
    events = []
    seen_ids = set()  # Avoid duplicates across locations

    search_queries = [
        'business-networking',
        'professional-networking',
        'tech-networking',
        'hr-networking',
        'networking-happy-hour',
        'networking-mixer'
    ]

    # Orlando and nearby cities
    locations = [
        'fl--orlando',
        'fl--maitland',
        'fl--altamonte-springs',
        'fl--winter-park',
        'fl--lake-mary',
        'fl--sanford'
    ]

    # Words to exclude (trainings, workshops, etc.)
    exclude_keywords = ['training', 'workshop', 'course', 'certification', 'bootcamp',
                        'seminar', 'class', 'lesson', 'tutorial', 'webinar', 'conference']

    for location in locations:
        for query in search_queries:
            try:
                url = f"https://www.eventbrite.com/d/{location}/{query}/"
                response = requests.get(url, headers=HEADERS, timeout=30)

                if response.status_code != 200:
                    continue

                # Eventbrite embeds event data in a script tag as JSON
                soup = BeautifulSoup(response.text, 'html.parser')

                # Look for the __SERVER_DATA__ script
                scripts = soup.find_all('script')
                for script in scripts:
                    if script.string and '__SERVER_DATA__' in script.string:
                        # Extract JSON data
                        match = re.search(r'window\.__SERVER_DATA__\s*=\s*({.*?});', script.string, re.DOTALL)
                        if match:
                            try:
                                data = json.loads(match.group(1))
                                # Navigate to events in the data structure
                                search_data = data.get('search_data', {})
                                event_list = search_data.get('events', {}).get('results', [])

                                for e in event_list:
                                    title = e.get('name', '')
                                    title_lower = title.lower()

                                    # Skip if title contains excluded keywords
                                    if any(kw in title_lower for kw in exclude_keywords):
                                        continue

                                    # Must contain "network" or be a professional mixer
                                    is_networking = 'network' in title_lower
                                    is_professional_mixer = 'mixer' in title_lower and ('professional' in title_lower or 'business' in title_lower)
                                    is_professional_connect = 'connect' in title_lower and ('professional' in title_lower or 'business' in title_lower)

                                    if not (is_networking or is_professional_mixer or is_professional_connect):
                                        continue

                                    event_id = generate_event_id(e.get('url', ''), title, e.get('start_date', ''))

                                    # Skip duplicates from different location searches
                                    if event_id in seen_ids:
                                        continue
                                    seen_ids.add(event_id)

                                    event = {
                                        'id': event_id,
                                        'title': title,
                                        'description': e.get('summary', ''),
                                        'start_date': e.get('start_date', ''),
                                        'end_date': e.get('end_date', ''),
                                        'location_name': e.get('primary_venue', {}).get('name', ''),
                                        'location_address': e.get('primary_venue', {}).get('address', {}).get('localized_address_display', ''),
                                        'url': e.get('url', ''),
                                        'image_url': e.get('image', {}).get('url', ''),
                                        'source': 'eventbrite',
                                        'category': query.replace('-', ' ').title(),
                                        'price': 'Free' if e.get('is_free') else e.get('ticket_availability', {}).get('minimum_ticket_price', {}).get('display', 'Paid'),
                                        'is_free': e.get('is_free', False),
                                        'is_online': e.get('is_online_event', False)
                                    }
                                    events.append(event)
                        except json.JSONDecodeError:
                            continue
                    break

            except Exception as e:
                print(f"Error fetching Eventbrite for {location}/{query}: {e}")
                continue

    return events


# ============== MEETUP FETCHER ==============

def fetch_meetup_events():
    """Fetch events from Meetup by scraping search results"""
    events = []
    seen_ids = set()

    search_queries = [
        'professional-networking',
        'business-networking',
        'tech-networking',
        'networking-happy-hour',
        'entrepreneurs-networking'
    ]

    # Orlando metro area locations
    locations = [
        'us--fl--Orlando',
        'us--fl--Maitland',
        'us--fl--Altamonte%20Springs',
        'us--fl--Winter%20Park',
        'us--fl--Lake%20Mary'
    ]

    # Words to exclude (trainings, workshops, etc.)
    exclude_keywords = ['training', 'workshop', 'course', 'certification', 'bootcamp',
                        'seminar', 'class', 'lesson', 'tutorial', 'webinar', 'conference']

    for location in locations:
        for query in search_queries:
            try:
                url = f"https://www.meetup.com/find/?keywords={query}&location={location}&source=EVENTS"
                response = requests.get(url, headers=HEADERS, timeout=30)

                if response.status_code != 200:
                    continue

                soup = BeautifulSoup(response.text, 'html.parser')

                # Meetup embeds data in Apollo state
                scripts = soup.find_all('script')
                for script in scripts:
                    if script.string and '__APOLLO_STATE__' in script.string:
                        match = re.search(r'window\.__APOLLO_STATE__\s*=\s*({.*?});', script.string, re.DOTALL)
                        if match:
                            try:
                                data = json.loads(match.group(1))

                                # Find event objects in Apollo cache
                                for key, value in data.items():
                                    if key.startswith('Event:') and isinstance(value, dict):
                                        title = value.get('title', '')
                                        event_url = value.get('eventUrl', '')

                                        if not title or not event_url:
                                            continue

                                        title_lower = title.lower()

                                        # Skip if title contains excluded keywords
                                        if any(kw in title_lower for kw in exclude_keywords):
                                            continue

                                        # Must contain "network" or be a professional mixer
                                        is_networking = 'network' in title_lower
                                        is_professional_mixer = 'mixer' in title_lower and ('professional' in title_lower or 'business' in title_lower)
                                        is_professional_connect = 'connect' in title_lower and ('professional' in title_lower or 'business' in title_lower)

                                        if not (is_networking or is_professional_mixer or is_professional_connect):
                                            continue

                                        # Parse date
                                        date_time = value.get('dateTime', '')

                                        event_id = generate_event_id(event_url, title, date_time)

                                        # Skip duplicates
                                        if event_id in seen_ids:
                                            continue
                                        seen_ids.add(event_id)

                                        # Get venue info
                                        venue_ref = value.get('venue')
                                        venue_name = ''
                                        venue_address = ''
                                        if venue_ref and isinstance(venue_ref, dict):
                                            venue_id = venue_ref.get('__ref', '')
                                            if venue_id and venue_id in data:
                                                venue_data = data[venue_id]
                                                venue_name = venue_data.get('name', '')
                                                venue_address = venue_data.get('address', '')

                                        event = {
                                            'id': event_id,
                                            'title': title,
                                            'description': value.get('description', '')[:500] if value.get('description') else '',
                                            'start_date': date_time,
                                            'end_date': value.get('endTime', ''),
                                            'location_name': venue_name,
                                            'location_address': venue_address,
                                            'url': event_url,
                                            'image_url': value.get('imageUrl', ''),
                                            'source': 'meetup',
                                            'category': query.replace('-', ' ').title(),
                                            'is_free': value.get('isFree', False),
                                            'is_online': value.get('isOnline', False)
                                        }
                                        events.append(event)

                            except json.JSONDecodeError:
                                continue
                        break

            except Exception as e:
                print(f"Error fetching Meetup for {location}/{query}: {e}")
            continue

    return events


# ============== REFRESH ALL SOURCES ==============

def refresh_all_events():
    """Refresh events from all sources"""
    results = {
        'eventbrite': {'found': 0, 'added': 0, 'status': 'pending'},
        'meetup': {'found': 0, 'added': 0, 'status': 'pending'}
    }

    # Fetch Eventbrite
    try:
        eb_events = fetch_eventbrite_events()
        results['eventbrite']['found'] = len(eb_events)
        for event in eb_events:
            save_event(event)
            results['eventbrite']['added'] += 1
        results['eventbrite']['status'] = 'success'
        log_refresh('eventbrite', results['eventbrite']['found'], results['eventbrite']['added'], 'success')
    except Exception as e:
        results['eventbrite']['status'] = 'error'
        results['eventbrite']['error'] = str(e)
        log_refresh('eventbrite', 0, 0, 'error', str(e))

    # Fetch Meetup
    try:
        meetup_events = fetch_meetup_events()
        results['meetup']['found'] = len(meetup_events)
        for event in meetup_events:
            save_event(event)
            results['meetup']['added'] += 1
        results['meetup']['status'] = 'success'
        log_refresh('meetup', results['meetup']['found'], results['meetup']['added'], 'success')
    except Exception as e:
        results['meetup']['status'] = 'error'
        results['meetup']['error'] = str(e)
        log_refresh('meetup', 0, 0, 'error', str(e))

    return results


# ============== ROUTES ==============

@app.route('/')
def index():
    """Main page - show all upcoming events"""
    return render_template('index.html')


@app.route('/api/events')
def get_events():
    """API endpoint to get events with optional filters"""
    conn = get_db()

    # Get query parameters
    source = request.args.get('source', '')
    category = request.args.get('category', '')
    free_only = request.args.get('free_only', 'false').lower() == 'true'
    search = request.args.get('search', '')

    # Build query
    query = "SELECT * FROM events WHERE start_date >= date('now')"
    params = []

    if source:
        query += " AND source = ?"
        params.append(source)

    if category:
        query += " AND category LIKE ?"
        params.append(f"%{category}%")

    if free_only:
        query += " AND is_free = 1"

    if search:
        query += " AND (title LIKE ? OR description LIKE ?)"
        params.extend([f"%{search}%", f"%{search}%"])

    query += " ORDER BY start_date ASC LIMIT 100"

    cursor = conn.execute(query, params)
    events = [dict(row) for row in cursor.fetchall()]
    conn.close()

    return jsonify({
        'events': events,
        'count': len(events)
    })


@app.route('/api/refresh', methods=['POST'])
def refresh_events():
    """Trigger a manual refresh of all event sources"""
    results = refresh_all_events()
    return jsonify({
        'status': 'completed',
        'results': results
    })


@app.route('/api/stats')
def get_stats():
    """Get statistics about stored events"""
    conn = get_db()

    stats = {}

    # Total events
    cursor = conn.execute("SELECT COUNT(*) as count FROM events")
    stats['total_events'] = cursor.fetchone()['count']

    # Events by source
    cursor = conn.execute("SELECT source, COUNT(*) as count FROM events GROUP BY source")
    stats['by_source'] = {row['source']: row['count'] for row in cursor.fetchall()}

    # Upcoming events
    cursor = conn.execute("SELECT COUNT(*) as count FROM events WHERE start_date >= date('now')")
    stats['upcoming_events'] = cursor.fetchone()['count']

    # Last refresh
    cursor = conn.execute("SELECT * FROM refresh_log ORDER BY created_at DESC LIMIT 5")
    stats['recent_refreshes'] = [dict(row) for row in cursor.fetchall()]

    conn.close()
    return jsonify(stats)


@app.route('/api/categories')
def get_categories():
    """Get list of event categories"""
    conn = get_db()
    cursor = conn.execute("SELECT DISTINCT category FROM events WHERE category != '' ORDER BY category")
    categories = [row['category'] for row in cursor.fetchall()]
    conn.close()
    return jsonify(categories)


# ============== SCHEDULER ==============

def setup_scheduler():
    """Set up daily refresh scheduler"""
    scheduler = BackgroundScheduler()
    # Run at 6 AM every day
    scheduler.add_job(func=refresh_all_events, trigger='cron', hour=6, minute=0)
    scheduler.start()
    atexit.register(lambda: scheduler.shutdown())


# ============== MAIN ==============

if __name__ == '__main__':
    init_db()

    # Do initial refresh if database is empty
    conn = get_db()
    cursor = conn.execute("SELECT COUNT(*) as count FROM events")
    if cursor.fetchone()['count'] == 0:
        print("Database empty, doing initial refresh...")
        refresh_all_events()
    conn.close()

    # Start scheduler for daily refresh
    setup_scheduler()

    app.run(debug=True, port=5001)
