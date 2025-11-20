import React, { useState, useEffect, useRef } from "react";
import { useAuth } from '../context/AuthContext';

type Props = {
  open: boolean;
  onClose: () => void;
  initial?: any; // undefined for create
  onSubmit: (payload: any) => Promise<void>;
  isSubmitting?: boolean;
};

type LocationSuggestion = {
  place_id: number;
  display_name: string;
  lat: string;
  lon: string;
  address?: {
    road?: string;
    city?: string;
    state?: string;
    postcode?: string;
    country?: string;
  };
};

export default function AppointmentFormModal({ open, onClose, initial, onSubmit, isSubmitting = false }: Props) {
  const { user } = useAuth();
  
  // Simplified form state - only essential fields
  const [form, setForm] = useState<any>({
    title: "",
    scheduled_date: "",
    location: "",
    is_virtual: false,
    meeting_link: "",
    provider_name: "",
    provider_email: "",
    provider_phone: "",
    reminder_enabled: false,
    reminder_email: "",
    notes: "",
    status: "scheduled",
  });

  // Location autocomplete state
  const [showLocationSuggestions, setShowLocationSuggestions] = useState(false);
  const [locationSuggestions, setLocationSuggestions] = useState<LocationSuggestion[]>([]);
  const [isSearchingLocation, setIsSearchingLocation] = useState(false);
  const [locationSearchError, setLocationSearchError] = useState<string | null>(null);
  const locationDebounceTimer = useRef<NodeJS.Timeout | null>(null);

  useEffect(() => {
    if (open) {
      if (initial) {
        setForm({
          title: initial.title || "",
          scheduled_date: initial.scheduled_date ? new Date(initial.scheduled_date).toISOString().slice(0, 16) : "",
          location: initial.location || "",
          is_virtual: initial.is_virtual ?? false,
          meeting_link: initial.meeting_link || "",
          provider_name: initial.provider_name || "",
          provider_email: initial.provider_email || "",
          provider_phone: initial.provider_phone || "",
          reminder_enabled: initial.reminder_enabled ?? false,
          reminder_email: initial.reminder_email || "",
          notes: initial.notes || "",
          status: initial.status || "scheduled",
        });
      } else {
        // Reset form when no initial data
        setForm({
          title: "",
          scheduled_date: "",
          location: "",
          is_virtual: false,
          meeting_link: "",
          provider_name: "",
          provider_email: "",
          provider_phone: "",
          reminder_enabled: false,
          reminder_email: "",
          notes: "",
          status: "scheduled",
        });
      }
    }
    // eslint-disable-next-line
  }, [initial, open]);
  
  // Cleanup timer on unmount
  useEffect(() => {
    return () => {
      if (locationDebounceTimer.current) {
        clearTimeout(locationDebounceTimer.current);
      }
    };
  }, []);

  if (!open) return null;

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    const payload = { ...form };
    
    // Validate required fields
    if (!payload.title || !payload.scheduled_date) {
      alert("Please fill in Title and Date & Time");
      return;
    }
    
    // If virtual, require meeting link; if not virtual, require location
    if (payload.is_virtual && !payload.meeting_link) {
      alert("Please provide a meeting link for virtual appointments");
      return;
    }
    if (!payload.is_virtual && !payload.location) {
      alert("Please provide a location for in-person appointments");
      return;
    }
    
    // If reminder enabled, require email
    if (payload.reminder_enabled && !payload.reminder_email) {
      alert("Please provide an email address for reminders");
      return;
    }
    
    // Convert datetime
    if (payload.scheduled_date) {
      payload.scheduled_date = new Date(payload.scheduled_date).toISOString();
    }
    
    // Clean up empty strings
    Object.keys(payload).forEach(key => {
      if (payload[key] === "") {
        payload[key] = null;
      }
    });
    
    console.log('Submitting appointment:', payload);
    await onSubmit(payload);
    onClose();
  };

  const set = (k: string, v: any) => setForm((s: any) => ({ ...s, [k]: v }));
  
  // Search locations using backend proxy (with caching & rate limiting)
  const searchLocations = async (query: string) => {
    if (query.length < 3) {
      setLocationSuggestions([]);
      setShowLocationSuggestions(false);
      return;
    }
    
    try {
      setIsSearchingLocation(true);
      setLocationSearchError(null); // Clear previous errors
      const token = await user?.getIdToken();
      
      // Call our backend proxy instead of Nominatim directly
      const response = await fetch(
        `http://127.0.0.1:8000/api/location-search?q=${encodeURIComponent(query)}`,
        {
          headers: {
            'Authorization': token ? `Bearer ${token}` : '',
          },
        }
      );
      
      if (!response.ok) {
        // Handle specific error codes with user-friendly messages
        if (response.status === 503) {
          setLocationSearchError('Location search is temporarily unavailable. You can still type your address manually.');
        } else if (response.status === 429) {
          setLocationSearchError('Please slow down - too many searches.');
        } else {
          setLocationSearchError('Location search failed. You can still type your address manually.');
        }
        throw new Error('Location search failed');
      }
      
      const results: LocationSuggestion[] = await response.json();
      setLocationSuggestions(results);
      setShowLocationSuggestions(results.length > 0);
      setLocationSearchError(null); // Clear error on success
    } catch (error) {
      console.error('Location search failed:', error);
      setLocationSuggestions([]);
      setShowLocationSuggestions(false);
      // Error message already set above
    } finally {
      setIsSearchingLocation(false);
    }
  };
  
  // Handle location input with debouncing (600ms to be nice to Nominatim)
  const handleLocationChange = (value: string) => {
    set("location", value);
    
    // Clear existing timer (cancels in-flight requests)
    if (locationDebounceTimer.current) {
      clearTimeout(locationDebounceTimer.current);
    }
    
    // Set new timer (600ms debounce - respects API rate limits)
    if (value.length >= 3) {
      locationDebounceTimer.current = setTimeout(() => {
        searchLocations(value);
      }, 600);
    } else {
      setLocationSuggestions([]);
      setShowLocationSuggestions(false);
    }
  };
  
  // Select location from dropdown
  const selectLocation = (loc: LocationSuggestion) => {
    set("location", loc.display_name);
    setShowLocationSuggestions(false);
    setLocationSuggestions([]);
  };

  return (
    <div className="modal-overlay" role="dialog" aria-modal="true">
      <div className="modal-content">
        <div className="modal-header">
          <h2 className="modal-title">{initial ? "Edit appointment" : "Add appointment"}</h2>
          <button onClick={onClose} aria-label="Close" className="modal-close">✕</button>
        </div>

        <form onSubmit={submit} className="appointment-form-simple">
          {/* Title */}
          <label className="full-width">
            Title*
            <input 
              required
              value={form.title} 
              onChange={e=>set("title", e.target.value)} 
              placeholder="e.g., Follow-up, Annual Checkup" 
            />
          </label>

          {/* Date & Time */}
          <label className="full-width">
            Date & Time*
            <input 
              type="datetime-local" 
              required
              value={form.scheduled_date} 
              onChange={e=>set("scheduled_date", e.target.value)} 
            />
          </label>

          {/* Virtual Appointment Toggle */}
          <label className="full-width checkbox-label">
            <input 
              type="checkbox" 
              checked={!!form.is_virtual} 
              onChange={e=>set("is_virtual", e.target.checked)} 
            />
            <span>Virtual Appointment</span>
          </label>

          {/* Location (if not virtual) with autocomplete */}
          {!form.is_virtual && (
            <label className="full-width">
              Location*
              <div className="autocomplete-wrapper">
                <input
                  value={form.location}
                  onChange={e => handleLocationChange(e.target.value)}
                  placeholder="Search for clinic, hospital, or address..."
                  onFocus={() => {
                    if (locationSuggestions.length > 0) {
                      setShowLocationSuggestions(true);
                    }
                  }}
                />
                {isSearchingLocation && (
                  <div className="autocomplete-loading">
                    <span className="loading-spinner">⏳</span> Searching...
                  </div>
                )}
                {locationSearchError && !isSearchingLocation && (
                  <div className="autocomplete-error">
                    ⚠️ {locationSearchError}
                  </div>
                )}
                {showLocationSuggestions && !isSearchingLocation && !locationSearchError && (
                  <ul className="autocomplete-suggestions">
                    {locationSuggestions.map(loc => (
                      <li 
                        key={loc.place_id} 
                        onClick={() => selectLocation(loc)}
                        className="autocomplete-item"
                      >
                        <div className="location-name">{loc.display_name}</div>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </label>
          )}

          {/* Meeting Link (if virtual) */}
          {form.is_virtual && (
            <label className="full-width">
              Meeting Link*
              <input 
                type="url"
                value={form.meeting_link}
                onChange={e=>set("meeting_link", e.target.value)}
                placeholder="https://zoom.us/j/... or Google Meet link"
              />
            </label>
          )}

          {/* Provider Info */}
          <label className="full-width">
            Provider Name
            <input
              value={form.provider_name}
              onChange={e=>set("provider_name", e.target.value)}
              placeholder="Dr. Smith"
            />
          </label>

          <div className="form-row">
            <label className="half-width">
              Provider Email
              <input
                type="email"
                value={form.provider_email}
                onChange={e=>set("provider_email", e.target.value)}
                placeholder="doctor@clinic.com"
              />
            </label>

            <label className="half-width">
              Provider Phone
              <input
                type="tel"
                value={form.provider_phone}
                onChange={e=>set("provider_phone", e.target.value)}
                placeholder="(555) 123-4567"
              />
            </label>
          </div>

          {/* Reminder */}
          <label className="full-width checkbox-label">
            <input 
              type="checkbox" 
              checked={!!form.reminder_enabled} 
              onChange={e=>set("reminder_enabled", e.target.checked)} 
            />
            <span>Enable email reminder</span>
          </label>

          {form.reminder_enabled && (
            <label className="full-width">
              Reminder Email*
              <input
                type="email"
                required={form.reminder_enabled}
                value={form.reminder_email}
                onChange={e=>set("reminder_email", e.target.value)}
                placeholder="your-email@example.com"
              />
              <small className="field-hint">We'll send a reminder 1 hour before your appointment</small>
            </label>
          )}

          {/* Notes */}
          <label className="full-width">
            Notes
            <textarea 
              rows={3}
              value={form.notes}
              onChange={e=>set("notes", e.target.value)}
              placeholder="Any additional notes about this appointment..."
            />
          </label>

          <div className="modal-actions">
            <button type="button" onClick={onClose} className="button subtle" disabled={isSubmitting}>
              Cancel
            </button>
            <button type="submit" className="button primary" disabled={isSubmitting}>
              {isSubmitting ? "Saving..." : (initial ? "Save changes" : "Add appointment")}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
