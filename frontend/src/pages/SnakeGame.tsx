import React, { useState, useEffect, useRef, useCallback } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import LoggedInNavbar from '../components/LoggedInNavbar';
import logo2 from '../assets/MediVise2.png';

type Direction = 'UP' | 'DOWN' | 'LEFT' | 'RIGHT';
type Position = { x: number; y: number };
type GamePhase = 'welcome' | 'playing' | 'paused' | 'gameOver';

// Icon Components
const TrophyIcon = () => (
  <svg width="20" height="20" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
    <path d="M6 9H4.5a2.5 2.5 0 0 1 0-5H6M18 9h1.5a2.5 2.5 0 0 0 0-5H18" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"/>
    <path d="M18 20H6M12 20v-4" stroke="currentColor" strokeWidth="2" strokeLinecap="round"/>
    <path d="M6 4h12v5c0 3.314-2.686 6-6 6s-6-2.686-6-6V4z" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"/>
  </svg>
);

const StarIcon = () => (
  <svg width="20" height="20" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
    <path d="M12 2l3.09 6.26L22 9.27l-5 4.87 1.18 6.88L12 17.77l-6.18 3.25L7 14.14 2 9.27l6.91-1.01L12 2z" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"/>
  </svg>
);

const GamepadIcon = () => (
  <svg width="20" height="20" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
    <path d="M6 12h4M8 10v4M15 11h.01M18 13h.01" stroke="currentColor" strokeWidth="2" strokeLinecap="round"/>
    <rect x="2" y="6" width="20" height="12" rx="4" stroke="currentColor" strokeWidth="2"/>
  </svg>
);

const LightbulbIcon = () => (
  <svg width="20" height="20" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
    <path d="M9 18h6M10 22h4M15 7a3 3 0 1 1-6 0 3 3 0 0 1 6 0z" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"/>
    <path d="M12 3v1M18.36 5.64l-.7.7M21 12h-1M5.64 5.64l.7.7M3 12h1" stroke="currentColor" strokeWidth="2" strokeLinecap="round"/>
    <path d="M9 10a5 5 0 0 0 2 4v2a1 1 0 0 0 1 1h0a1 1 0 0 0 1-1v-2a5 5 0 0 0 2-4" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"/>
  </svg>
);

const GRID_SIZE = 25;
const CELL_SIZE = 20;
const INITIAL_SPEED = 150;
const SPEED_INCREMENT = 5;

export default function SnakeGame() {
  const navigate = useNavigate();
  const [phase, setPhase] = useState<GamePhase>('welcome');
  const [snake, setSnake] = useState<Position[]>([{ x: 10, y: 10 }]);
  const [food, setFood] = useState<Position>({ x: 15, y: 15 });
  const [direction, setDirection] = useState<Direction>('RIGHT');
  const [nextDirection, setNextDirection] = useState<Direction>('RIGHT');
  const [score, setScore] = useState(0);
  const [highScore, setHighScore] = useState(0);
  const [speed, setSpeed] = useState(INITIAL_SPEED);
  const [wallsEnabled, setWallsEnabled] = useState(true);
  const gameLoopRef = useRef<NodeJS.Timeout | null>(null);

  // Load high score from localStorage
  useEffect(() => {
    const savedHighScore = localStorage.getItem('snakeHighScore');
    if (savedHighScore) {
      setHighScore(parseInt(savedHighScore, 10));
    }
  }, []);

  // Generate random food position
  const generateFood = useCallback((snakeBody: Position[]): Position => {
    let newFood: Position;
    do {
      newFood = {
        x: Math.floor(Math.random() * GRID_SIZE),
        y: Math.floor(Math.random() * GRID_SIZE),
      };
    } while (snakeBody.some(segment => segment.x === newFood.x && segment.y === newFood.y));
    return newFood;
  }, []);

  // Start game
  const startGame = () => {
    const initialSnake = [{ x: 10, y: 10 }];
    setSnake(initialSnake);
    setFood(generateFood(initialSnake));
    setDirection('RIGHT');
    setNextDirection('RIGHT');
    setScore(0);
    setSpeed(INITIAL_SPEED);
    setPhase('playing');
  };

  // Pause/Resume game
  const togglePause = () => {
    if (phase === 'playing') {
      setPhase('paused');
    } else if (phase === 'paused') {
      setPhase('playing');
    }
  };

  // Game over
  const endGame = useCallback(() => {
    setPhase('gameOver');
    if (score > highScore) {
      setHighScore(score);
      localStorage.setItem('snakeHighScore', score.toString());
    }
  }, [score, highScore]);

  // Handle keyboard input
  useEffect(() => {
    const handleKeyPress = (e: KeyboardEvent) => {
      // Prevent arrow keys from scrolling the page
      if (['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight', ' '].includes(e.key)) {
        e.preventDefault();
      }

      if (phase === 'welcome') {
        if (e.key === 'Enter' || e.key === ' ') {
          startGame();
        }
        return;
      }

      if (phase === 'gameOver') {
        if (e.key === 'Enter' || e.key === ' ') {
          startGame();
        }
        return;
      }

      if (e.key === 'Escape' || e.key === 'p' || e.key === 'P') {
        togglePause();
        return;
      }

      if (phase !== 'playing') return;

      switch (e.key) {
        case 'ArrowUp':
        case 'w':
        case 'W':
          if (direction !== 'DOWN') setNextDirection('UP');
          break;
        case 'ArrowDown':
        case 's':
        case 'S':
          if (direction !== 'UP') setNextDirection('DOWN');
          break;
        case 'ArrowLeft':
        case 'a':
        case 'A':
          if (direction !== 'RIGHT') setNextDirection('LEFT');
          break;
        case 'ArrowRight':
        case 'd':
        case 'D':
          if (direction !== 'LEFT') setNextDirection('RIGHT');
          break;
      }
    };

    window.addEventListener('keydown', handleKeyPress);
    return () => window.removeEventListener('keydown', handleKeyPress);
  }, [phase, direction]);

  // Game loop
  useEffect(() => {
    if (phase !== 'playing') {
      if (gameLoopRef.current) {
        clearInterval(gameLoopRef.current);
      }
      return;
    }

    gameLoopRef.current = setInterval(() => {
      setDirection(nextDirection);
      
      setSnake(prevSnake => {
        const head = prevSnake[0];
        let newHead: Position;

        switch (nextDirection) {
          case 'UP':
            newHead = { x: head.x, y: head.y - 1 };
            break;
          case 'DOWN':
            newHead = { x: head.x, y: head.y + 1 };
            break;
          case 'LEFT':
            newHead = { x: head.x - 1, y: head.y };
            break;
          case 'RIGHT':
            newHead = { x: head.x + 1, y: head.y };
            break;
        }

        // Handle walls
        if (wallsEnabled) {
          // Check wall collision - game over if hit
          if (
            newHead.x < 0 || newHead.x >= GRID_SIZE ||
            newHead.y < 0 || newHead.y >= GRID_SIZE
          ) {
            endGame();
            return prevSnake;
          }
        } else {
          // Wrap head around the grid
          if (newHead.x < 0) newHead.x = GRID_SIZE - 1;
          else if (newHead.x >= GRID_SIZE) newHead.x = 0;

          if (newHead.y < 0) newHead.y = GRID_SIZE - 1;
          else if (newHead.y >= GRID_SIZE) newHead.y = 0;
        }

        // Check self collision
        if (prevSnake.some(segment => segment.x === newHead.x && segment.y === newHead.y)) {
          endGame();
          return prevSnake;
        }

        const newSnake = [newHead, ...prevSnake];

        // Check food collision
        if (newHead.x === food.x && newHead.y === food.y) {
          setScore(prev => prev + 10);
          setFood(generateFood(newSnake));
          // Increase speed slightly
          setSpeed(prev => Math.max(50, prev - SPEED_INCREMENT));
          return newSnake;
        }

        // Remove tail if no food eaten
        newSnake.pop();
        return newSnake;
      });
    }, speed);

    return () => {
      if (gameLoopRef.current) {
        clearInterval(gameLoopRef.current);
      }
    };
  }, [phase, nextDirection, food, speed, wallsEnabled, endGame, generateFood]);

  return (
    <div className="dashboard-page">
      <Link to="/about">
        <img src={logo2} alt="MediVise" className="nav-logo-small" />
      </Link>
      <LoggedInNavbar />

      <div className="dashboard-content" style={{ maxWidth: 700 }}>
        {/* Header - Always visible */}
        <div className="breathing-header">
          <h1 className="dashboard-title">Snake Game</h1>
          <p className="breathing-subtitle">A fun break for your mind</p>
        </div>

        <div className="snake-game-container">
          <div className="snake-game-layout">
            {/* Left Sidebar - Scores and Actions */}
            <div className="snake-sidebar">
              {/* Score Display */}
              <div className="snake-score-sidebar">
                <div className="snake-score-item">
                  <span className="snake-score-label">Score</span>
                  <span className="snake-score-value">{score}</span>
                </div>
                <div className="snake-score-item">
                  <span className="snake-score-label">High Score</span>
                  <span className="snake-score-value">{highScore}</span>
                </div>
              </div>

              {/* Walls Toggle - Only show when not playing */}
              {phase !== 'playing' && (
                <div className="snake-walls-toggle">
                  <label className="snake-toggle-label">
                    <input
                      type="checkbox"
                      checked={wallsEnabled}
                      onChange={(e) => setWallsEnabled(e.target.checked)}
                      className="snake-toggle-input"
                    />
                    <span className="snake-toggle-slider"></span>
                    <span className="snake-toggle-text">Walls {wallsEnabled ? 'On' : 'Off'}</span>
                  </label>
                </div>
              )}

              {/* Actions - Only for paused and game over */}
              {(phase === 'paused' || phase === 'gameOver') && (
                <div className="snake-sidebar-actions">
                  {phase === 'paused' && (
                    <>
                      <button 
                        className="breathing-start-btn"
                        onClick={togglePause}
                        aria-label="Resume game"
                      >
                        Resume
                      </button>
                      <button 
                        className="breathing-secondary-btn"
                        onClick={() => navigate('/game')}
                        aria-label="Return to games page"
                      >
                        Back to Games
                      </button>
                    </>
                  )}

                  {phase === 'gameOver' && (
                    <>
                      <button 
                        className="breathing-start-btn"
                        onClick={startGame}
                        aria-label="Play again"
                      >
                        Play Again
                      </button>
                      <button 
                        className="breathing-secondary-btn"
                        onClick={() => navigate('/game')}
                        aria-label="Return to games page"
                      >
                        Back to Games
                      </button>
                    </>
                  )}
                </div>
              )}
            </div>

            {/* Game Canvas - Center */}
            <div className="snake-game-wrapper">
              <div 
                className="snake-game-canvas"
                style={{
                  width: GRID_SIZE * CELL_SIZE,
                  height: GRID_SIZE * CELL_SIZE,
                }}
              >
                {/* Snake */}
            {snake.map((segment, index) => (
              <div
                key={index}
                className="snake-segment"
                style={{
                  left: segment.x * CELL_SIZE,
                  top: segment.y * CELL_SIZE,
                  width: CELL_SIZE,
                  height: CELL_SIZE,
                  backgroundColor: index === 0 ? '#8b5cf6' : '#a78bfa',
                }}
              />
            ))}

                {/* Food */}
                <div
                  className="snake-food"
                  style={{
                    left: food.x * CELL_SIZE,
                    top: food.y * CELL_SIZE,
                    width: CELL_SIZE,
                    height: CELL_SIZE,
                  }}
                />

                {/* Overlay messages */}
                {phase === 'welcome' && (
                  <div className="snake-overlay">
                    <div className="snake-overlay-content">
                      <h2>Ready to Play?</h2>
                      <p className="snake-overlay-main">Press Space or Enter to start</p>
                      <div className="snake-tips-inline">
                        <p>↑ ↓ ← → or WASD to move • ESC to pause</p>
                      </div>
                    </div>
                  </div>
                )}

                {phase === 'paused' && (
                  <div className="snake-overlay">
                    <div className="snake-overlay-content">
                      <h2>Paused</h2>
                      <p>Press ESC or P to resume</p>
                    </div>
                  </div>
                )}

                {phase === 'gameOver' && (
                  <div className="snake-overlay">
                    <div className="snake-overlay-content">
                      <h2>Game Over!</h2>
                      <p className="snake-final-score">Score: {score}</p>
                      {score > highScore && <p className="snake-new-record">🎉 New High Score!</p>}
                    </div>
                  </div>
                )}
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}

