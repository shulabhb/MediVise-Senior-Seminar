import React, { useState, useEffect, useRef } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import LoggedInNavbar from '../components/LoggedInNavbar';
import logo2 from '../assets/MediVise2.png';

type BreathingPhase = 'welcome' | 'inhale' | 'hold' | 'exhale' | 'complete';

// Icon Components
const ClockIcon = () => (
  <svg width="20" height="20" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
    <circle cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="2"/>
    <path d="M12 6v6l4 2" stroke="currentColor" strokeWidth="2" strokeLinecap="round"/>
  </svg>
);

const RefreshIcon = () => (
  <svg width="20" height="20" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
    <path d="M21.5 2v6h-6M2.5 22v-6h6M2 11.5a10 10 0 0 1 18.8-4.3M22 12.5a10 10 0 0 1-18.8 4.2" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"/>
  </svg>
);

const HeartIcon = () => (
  <svg width="20" height="20" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
    <path d="M20.84 4.61a5.5 5.5 0 0 0-7.78 0L12 5.67l-1.06-1.06a5.5 5.5 0 0 0-7.78 7.78l1.06 1.06L12 21.23l7.78-7.78 1.06-1.06a5.5 5.5 0 0 0 0-7.78z" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"/>
  </svg>
);

const LightbulbIcon = () => (
  <svg width="20" height="20" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
    <path d="M9 18h6M10 22h4M15 7a3 3 0 1 1-6 0 3 3 0 0 1 6 0z" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"/>
    <path d="M12 3v1M18.36 5.64l-.7.7M21 12h-1M5.64 5.64l.7.7M3 12h1" stroke="currentColor" strokeWidth="2" strokeLinecap="round"/>
    <path d="M9 10a5 5 0 0 0 2 4v2a1 1 0 0 0 1 1h0a1 1 0 0 0 1-1v-2a5 5 0 0 0 2-4" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"/>
  </svg>
);

export default function BreathingExercise() {
  const navigate = useNavigate();
  const [phase, setPhase] = useState<BreathingPhase>('welcome');
  const [cycle, setCycle] = useState(0);
  const [isActive, setIsActive] = useState(false);
  const [timeRemaining, setTimeRemaining] = useState(0);
  const intervalRef = useRef<NodeJS.Timeout | null>(null);
  const animationRef = useRef<number | null>(null);

  const breathingCycle = {
    inhale: 4,    // 4 seconds to breathe in
    hold: 4,      // 4 seconds to hold
    exhale: 4,    // 4 seconds to breathe out
  };

  const totalCycleTime = breathingCycle.inhale + breathingCycle.hold + breathingCycle.exhale;
  const maxCycles = 4; // Complete 4 breathing cycles

  const startBreathing = () => {
    setPhase('inhale');
    setCycle(1);
    setIsActive(true);
    setTimeRemaining(breathingCycle.inhale);
  };

  const stopBreathing = () => {
    setIsActive(false);
    setPhase('welcome');
    setCycle(0);
    setTimeRemaining(0);
    if (intervalRef.current) {
      clearInterval(intervalRef.current);
    }
    if (animationRef.current) {
      cancelAnimationFrame(animationRef.current);
    }
  };

  const completeSession = () => {
    setIsActive(false);
    setPhase('complete');
    setTimeRemaining(0);
    if (intervalRef.current) {
      clearInterval(intervalRef.current);
    }
  };

  useEffect(() => {
    if (!isActive) return;

    const runBreathingCycle = () => {
      let currentTime = 0;
      let currentCycle = 1;
      let currentPhase: BreathingPhase = 'inhale';

      const updateCycle = () => {
        if (currentTime >= totalCycleTime) {
          currentCycle++;
          currentTime = 0;
          currentPhase = 'inhale';
        }

        if (currentCycle > maxCycles) {
          completeSession();
          return;
        }

        // Determine current phase
        if (currentTime < breathingCycle.inhale) {
          currentPhase = 'inhale';
          setTimeRemaining(breathingCycle.inhale - currentTime);
        } else if (currentTime < breathingCycle.inhale + breathingCycle.hold) {
          currentPhase = 'hold';
          setTimeRemaining(breathingCycle.inhale + breathingCycle.hold - currentTime);
        } else {
          currentPhase = 'exhale';
          setTimeRemaining(totalCycleTime - currentTime);
        }

        setPhase(currentPhase);
        setCycle(currentCycle);
        currentTime += 0.1;

        if (isActive && currentCycle <= maxCycles) {
          intervalRef.current = setTimeout(updateCycle, 100);
        }
      };

      updateCycle();
    };

    runBreathingCycle();

    return () => {
      if (intervalRef.current) {
        clearInterval(intervalRef.current);
      }
    };
  }, [isActive]);

  const getPhaseText = () => {
    switch (phase) {
      case 'welcome':
        return 'Welcome to Breathing Exercise';
      case 'inhale':
        return 'Breathe In';
      case 'hold':
        return 'Hold';
      case 'exhale':
        return 'Breathe Out';
      case 'complete':
        return 'Session Complete';
      default:
        return '';
    }
  };

  const getPhaseInstructions = () => {
    switch (phase) {
      case 'welcome':
        return 'Take a moment to relax and focus on your breathing. This exercise will guide you through 4 calming breathing cycles.';
      case 'inhale':
        return 'Slowly breathe in through your nose...';
      case 'hold':
        return 'Hold your breath gently...';
      case 'exhale':
        return 'Slowly breathe out through your mouth...';
      case 'complete':
        return 'Great job! You\'ve completed your breathing exercise. Take a moment to notice how you feel.';
      default:
        return '';
    }
  };

  const getBreathingScale = () => {
    if (phase === 'welcome' || phase === 'complete') return 1;
    
    const progress = timeRemaining / (phase === 'inhale' ? breathingCycle.inhale : 
                                    phase === 'hold' ? breathingCycle.hold : 
                                    breathingCycle.exhale);
    
    if (phase === 'inhale') {
      return 1 + (1 - progress) * 0.5; // Scale from 1 to 1.5
    } else if (phase === 'hold') {
      return 1.5; // Stay at max scale
    } else {
      return 1.5 - (1 - progress) * 0.5; // Scale from 1.5 to 1
    }
  };

  const getBreathingOpacity = () => {
    if (phase === 'welcome' || phase === 'complete') return 0.8;
    
    const progress = timeRemaining / (phase === 'inhale' ? breathingCycle.inhale : 
                                    phase === 'hold' ? breathingCycle.hold : 
                                    breathingCycle.exhale);
    
    return 0.6 + (1 - progress) * 0.4; // Fade from 0.6 to 1.0
  };

  return (
    <div className="dashboard-page">
      <Link to="/about">
        <img src={logo2} alt="MediVise" className="nav-logo-small" />
      </Link>
      <LoggedInNavbar />

      <div className="dashboard-content" style={{ maxWidth: 800 }}>
        <div className="breathing-header">
          <h1 className="dashboard-title">Breathing Exercise</h1>
          <p className="breathing-subtitle">Calm your mind and reduce anxiety</p>
        </div>

        <div className="breathing-card">
          {/* Breathing Circle - Only show during active breathing */}
          {phase !== 'welcome' && phase !== 'complete' && (
            <div className="breathing-circle-wrapper">
              <div 
                className="breathing-circle"
                style={{
                  transform: `scale(${getBreathingScale()})`,
                  opacity: getBreathingOpacity(),
                  backgroundColor: phase === 'inhale' ? '#10b981' : 
                                  phase === 'hold' ? '#3b82f6' : 
                                  phase === 'exhale' ? '#8b5cf6' : '#8b5cf6'
                }}
                role="img"
                aria-label={`Breathing circle, current phase: ${phase}`}
              >
                <div className="breathing-circle-content">
                  <div className="cycle-counter" aria-live="polite">
                    Cycle {cycle}/{maxCycles}
                  </div>
                  <div className="phase-text">{getPhaseText()}</div>
                  <div className="time-remaining" aria-live="polite" aria-atomic="true">
                    {Math.ceil(timeRemaining)}s
                  </div>
                </div>
              </div>
            </div>
          )}

          {/* Instructions */}
          <div className="breathing-instructions">
            <p className="instruction-text" aria-live="polite">
              {getPhaseInstructions()}
            </p>
          </div>

          {/* Actions */}
          <div className="breathing-actions">
            {phase === 'welcome' && (
              <>
                <button 
                  className="breathing-start-btn"
                  onClick={startBreathing}
                  aria-label="Start breathing exercise"
                >
                  Start Exercise
                </button>
                <div className="breathing-info-grid">
                  <div className="info-badge">
                    <span className="info-icon" aria-label="Duration">
                      <ClockIcon />
                    </span>
                    <span>~1 minute</span>
                  </div>
                  <div className="info-badge">
                    <span className="info-icon" aria-label="Cycles">
                      <RefreshIcon />
                    </span>
                    <span>4 cycles</span>
                  </div>
                  <div className="info-badge">
                    <span className="info-icon" aria-label="Benefits">
                      <HeartIcon />
                    </span>
                    <span>Reduces stress</span>
                  </div>
                </div>
              </>
            )}

            {phase === 'complete' && (
              <div className="breathing-actions-row">
                <button 
                  className="breathing-start-btn"
                  onClick={startBreathing}
                  aria-label="Start another breathing session"
                >
                  Start Again
                </button>
                <button 
                  className="breathing-secondary-btn"
                  onClick={() => navigate('/game')}
                  aria-label="Return to games page"
                >
                  Back to Games
                </button>
              </div>
            )}

            {isActive && (
              <button 
                className="breathing-stop-btn"
                onClick={stopBreathing}
                aria-label="Stop breathing exercise"
              >
                Stop Exercise
              </button>
            )}
          </div>
        </div>

        {phase === 'welcome' && (
          <div className="breathing-tips-card">
            <h3 className="tips-title">
              <span className="tips-icon"><LightbulbIcon /></span>
              Tips for Better Results
            </h3>
            <ul className="tips-list">
              <li>Find a quiet, comfortable place</li>
              <li>Close your eyes and focus on your breath</li>
              <li>Let your breath flow naturally</li>
              <li>Stop if you feel dizzy</li>
            </ul>
          </div>
        )}
      </div>
    </div>
  );
}
