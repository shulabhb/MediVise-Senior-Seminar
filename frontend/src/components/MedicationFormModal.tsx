import React, { useState, useEffect, useRef } from "react";
import { useAuth } from '../context/AuthContext';

type Props = {
  open: boolean;
  onClose: () => void;
  initial?: any; // undefined for create
  onSubmit: (payload: any) => Promise<void>;
  isSubmitting?: boolean;
};

type MedicationSuggestion = {
  rxcui: string;
  name: string;
  synonym?: string;
  tty?: string;
};

export default function MedicationFormModal({ open, onClose, initial, onSubmit, isSubmitting = false }: Props) {
  const { user } = useAuth();
  const [form, setForm] = useState<any>({
    name: "",
    dose_strength: "",
    frequency: "",
    directions: "",
    start_date: null,
    end_date: null,
    notes: "",
    is_active: true,
    reminder_enabled: false,
    reminder_date: null,
  });
  
  // Autocomplete state
  const [showSuggestions, setShowSuggestions] = useState(false);
  const [suggestions, setSuggestions] = useState<MedicationSuggestion[]>([]);
  const [isSearching, setIsSearching] = useState(false);
  const debounceTimer = useRef<NodeJS.Timeout | null>(null);

  useEffect(() => {
    if (open) {
      if (initial) {
        setForm({
          name: initial.name || "",
          dose_strength: initial.dose_strength || "",
          frequency: initial.frequency || "",
          directions: initial.directions || "",
          start_date: initial.start_date || null,
          end_date: initial.end_date || null,
          notes: initial.notes || "",
          is_active: initial.is_active ?? true,
          reminder_enabled: initial.reminder_enabled ?? false,
          reminder_date: initial.reminder_date || null,
        });
      } else {
        // Reset form when no initial data
        setForm({
          name: "",
          dose_strength: "",
          frequency: "",
          directions: "",
          start_date: null,
          end_date: null,
          notes: "",
          is_active: true,
          reminder_enabled: false,
          reminder_date: null,
        });
      }
    }
    // eslint-disable-next-line
  }, [initial, open]);
  
  // Cleanup timer on unmount (MUST be before early return)
  useEffect(() => {
    return () => {
      if (debounceTimer.current) {
        clearTimeout(debounceTimer.current);
      }
    };
  }, []);

  if (!open) return null;

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    const payload = { ...form };
    
    // Ensure required fields are not empty
    if (!payload.name || !payload.dose_strength || !payload.frequency) {
      alert("Please fill in all required fields (Name, Dose Strength, Frequency)");
      return;
    }
    
    console.log('Submitting payload:', payload);
    await onSubmit(payload);
  };

  const set = (k: string, v: any) => setForm((s: any) => ({ ...s, [k]: v }));
  
  // Fetch medication suggestions from RxNorm API
  const searchMedications = async (query: string) => {
    if (query.length < 2) {
      setSuggestions([]);
      setShowSuggestions(false);
      return;
    }
    
    try {
      setIsSearching(true);
      const token = await user?.getIdToken();
      
      const response = await fetch(
        `http://127.0.0.1:8000/api/medications/search?q=${encodeURIComponent(query)}`,
        {
          headers: {
            'Authorization': token ? `Bearer ${token}` : '',
          },
        }
      );
      
      if (!response.ok) {
        throw new Error('Search failed');
      }
      
      const results: MedicationSuggestion[] = await response.json();
      setSuggestions(results);
      setShowSuggestions(results.length > 0);
    } catch (error) {
      console.error('Medication search failed:', error);
      setSuggestions([]);
      setShowSuggestions(false);
    } finally {
      setIsSearching(false);
    }
  };
  
  // Handle medication name input with debouncing
  const handleNameChange = (value: string) => {
    set("name", value);
    
    // Clear existing timer
    if (debounceTimer.current) {
      clearTimeout(debounceTimer.current);
    }
    
    // Set new timer (300ms debounce)
    if (value.length >= 2) {
      debounceTimer.current = setTimeout(() => {
        searchMedications(value);
      }, 300);
    } else {
      setSuggestions([]);
      setShowSuggestions(false);
    }
  };
  
  // Select medication from dropdown
  const selectMedication = (med: MedicationSuggestion) => {
    // Use brand name if available, otherwise use the main name
    const displayName = med.name;
    set("name", displayName);
    setShowSuggestions(false);
    setSuggestions([]);
  };

  return (
    <div className="modal-overlay" role="dialog" aria-modal="true">
      <div className="modal-content">
        <div className="modal-header">
          <h2 className="modal-title">{initial ? "Edit medication" : "Add medication"}</h2>
          <button onClick={onClose} aria-label="Close" className="modal-close">✕</button>
        </div>

        <form onSubmit={submit} className="modal-form medication-form-simple">
          {/* Medication Name with Autocomplete */}
          <label className="full-width autocomplete-wrapper">
            Medication Name*
            <input 
              required
              value={form.name} 
              onChange={e => handleNameChange(e.target.value)}
              onFocus={() => form.name.length >= 2 && setShowSuggestions(suggestions.length > 0)}
              onBlur={() => setTimeout(() => setShowSuggestions(false), 200)}
              placeholder="Start typing medication name (e.g., Lisinopril, Metformin)"
              autoComplete="off"
            />
            {isSearching && (
              <div className="autocomplete-loading">
                <span className="loading-spinner">⏳</span> Searching...
              </div>
            )}
            {showSuggestions && !isSearching && (
              <ul className="autocomplete-suggestions">
                {suggestions.map(med => (
                  <li 
                    key={med.rxcui} 
                    onClick={() => selectMedication(med)}
                    className="autocomplete-item"
                  >
                    <div className="med-name">{med.name}</div>
                    {med.synonym && med.synonym !== med.name && (
                      <div className="med-synonym">{med.synonym}</div>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </label>

          {/* Dose Strength */}
          <label>
            Dose Strength*
            <input 
              required
              value={form.dose_strength} 
              onChange={e => set("dose_strength", e.target.value)} 
              placeholder="e.g., 10 mg, 500 mg, 1 tablet"
            />
          </label>

          {/* Frequency */}
          <label>
            Frequency*
            <input 
              required
              value={form.frequency} 
              onChange={e => set("frequency", e.target.value)} 
              placeholder="e.g., Once daily, Twice daily, As needed"
            />
          </label>

          {/* Directions */}
          <label className="full-width">
            Directions
            <textarea 
              rows={2}
              value={form.directions} 
              onChange={e => set("directions", e.target.value)} 
              placeholder="e.g., Take with food in the morning, Take at bedtime"
            />
          </label>

          {/* Start Date */}
          <label>
            Start Date
            <input 
              type="date"
              value={form.start_date || ""} 
              onChange={e => set("start_date", e.target.value || null)} 
            />
          </label>

          {/* End Date */}
          <label>
            End Date (if applicable)
            <input 
              type="date"
              value={form.end_date || ""} 
              onChange={e => set("end_date", e.target.value || null)} 
            />
          </label>

          {/* Notes */}
          <label className="full-width">
            Notes
            <textarea 
              rows={3}
              value={form.notes} 
              onChange={e => set("notes", e.target.value)} 
              placeholder="Any additional information (side effects, reminders, etc.)"
            />
          </label>

          {/* Active Status */}
          <label className="full-width checkbox-label">
            <input 
              type="checkbox" 
              checked={!!form.is_active} 
              onChange={e => set("is_active", e.target.checked)} 
            />
            <span>Currently taking this medication</span>
          </label>

          {/* Refill Reminder */}
          <label className="full-width checkbox-label">
            <input 
              type="checkbox" 
              checked={!!form.reminder_enabled} 
              onChange={e => set("reminder_enabled", e.target.checked)} 
            />
            <span>Enable refill reminder</span>
          </label>

          {/* Reminder Date (shown when reminder is enabled) */}
          {form.reminder_enabled && (
            <label className="full-width">
              Reminder Date
              <input 
                type="date"
                value={form.reminder_date || ""} 
                onChange={e => set("reminder_date", e.target.value || null)} 
                placeholder="When should we remind you?"
              />
              <small className="field-hint">We'll remind you to refill on this date</small>
            </label>
          )}

          <div className="modal-actions">
            <button type="button" onClick={onClose} className="button subtle" disabled={isSubmitting}>
              Cancel
            </button>
            <button type="submit" className="button primary" disabled={isSubmitting}>
              {isSubmitting ? "Saving..." : (initial ? "Save changes" : "Add medication")}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
