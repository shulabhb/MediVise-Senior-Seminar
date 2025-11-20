# MediVise

MediVise is a full-stack web application that helps users understand and manage their medical information through AI-powered document analysis and conversational assistance. This project was developed as my capstone project at DePauw University.

## Overview

The application allows users to upload medical documents (PDFs, lab reports, visit summaries) and receive plain-language explanations of their contents. Users can ask questions about their documents, track medications and appointments, and maintain a long-term health summary that builds over time.

## Features

- **Document Analysis**: Upload medical PDFs and receive structured summaries with key findings, medications, and instructions
- **Conversational AI**: Chat with an AI assistant that understands context from your documents and conversation history
- **Semantic Search**: Hybrid retrieval system combining semantic embeddings with keyword search for accurate information finding
- **Document Memory**: Each conversation remembers its active document, allowing natural follow-up questions
- **Medication Tracking**: Manage and track medications with dosage and schedule information
- **Appointment Management**: Schedule and organize medical appointments
- **Health Summary**: Long-term health summary that builds from your documents and conversations

## Tech Stack

**Frontend:**
- React 18 with TypeScript
- Vite for build tooling
- Firebase Authentication
- React Router for navigation

**Backend:**
- FastAPI (Python)
- SQLAlchemy ORM
- PostgreSQL (SQLite for development)
- Ollama for local LLM inference
- Vector embeddings for semantic search

**Infrastructure:**
- Firebase for authentication
- Supabase for cloud database (optional)

## Project Structure

```
MediVise/
├── frontend/                 # React frontend application
│   ├── src/
│   │   ├── components/      # Reusable React components
│   │   ├── pages/          # Page components
│   │   ├── context/        # React context providers
│   │   ├── lib/            # Utility libraries
│   │   └── routes/         # Route components
│   ├── public/             # Static assets
│   └── package.json        # Frontend dependencies
├── backend/                 # FastAPI backend application
│   ├── app/
│   │   ├── main.py         # FastAPI application
│   │   ├── models.py      # SQLAlchemy models
│   │   ├── database.py    # Database configuration
│   │   └── auth.py        # Authentication utilities
│   ├── requirements.txt    # Python dependencies
│   └── run.sh             # Backend startup script
└── README.md              # Project documentation
```

## Getting Started

### Prerequisites

- Node.js 18+ and npm
- Python 3.9+
- Ollama installed and running locally
- Firebase project with authentication enabled

### Installation

1. Clone the repository:
```bash
git clone https://github.com/shulabhb/MediVise-Capstone-Project.git
cd MediVise-Final
```

2. Set up the backend:
```bash
cd backend
pip install -r requirements.txt
```

3. Set up the frontend:
```bash
cd frontend
npm install
```

4. Configure environment variables:
   - Backend: Create `.env` file with `DATABASE_URL` and Firebase credentials
   - Frontend: Create `.env.local` with Firebase configuration

5. Start the backend:
```bash
cd backend
python -m uvicorn app.main:app --reload
```

6. Start the frontend:
```bash
cd frontend
npm run dev
```

## Key Components

- **Document Processing**: PDF text extraction and chunking for semantic search
- **LLM Integration**: Structured JSON output for consistent document summaries
- **Context Management**: Smart context building that prioritizes relevant information
- **Conversation Memory**: Per-conversation document pinning for context persistence

## Configuration

### Firebase Setup
1. Create a Firebase project
2. Enable Authentication
3. Download service account key
4. Place in `backend/secrets/firebase-admin.json`

## API Endpoints

### Authentication
- `POST /users` - Create user profile
- `GET /users/me` - Get current user

### Chat
- `GET /chat/conversations` - List user conversations
- `POST /chat/conversations` - Create new conversation
- `GET /chat/conversations/{id}` - Get conversation details
- `POST /chat/message` - Send message
- `PATCH /chat/conversations/{id}` - Update conversation
- `DELETE /chat/conversations/{id}` - Delete conversation

### Health
- `GET /health` - Application health check

## UI Components

### Chat Interface
- **Sidebar**: Conversation history with search
- **Message Area**: Real-time chat with AI responses
- **Input**: Message composition with file upload
- **Status**: Typing indicators and message status

### User Dashboard
- **Profile Management**: User information and settings
- **Conversation History**: Past chat sessions
- **Document Library**: Uploaded files and analysis
- **Settings**: Application preferences

## Security Features

- **Firebase Authentication**: Secure user authentication
- **CORS Protection**: Cross-origin request security
- **Database Encryption**: SSL-encrypted database connections
- **Input Validation**: Pydantic model validation
- **SQL Injection Protection**: SQLAlchemy ORM protection

## Deployment

### Frontend Deployment
```bash
cd frontend
npm run build
# Deploy dist/ folder to your hosting service
```

### Backend Deployment
```bash
cd backend
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

## 📈 Performance Features

- **Connection Pooling**: Database connection optimization
- **Lazy Loading**: Component-based code splitting
- **Caching**: API response caching
- **Compression**: Gzip compression for responses
- **CDN Ready**: Static asset optimization

## Contributing

1. Fork the repository
2. Create a feature branch
3. Make your changes
4. Add tests if applicable
5. Submit a pull request

## License

This project is licensed under the MIT License - see the LICENSE file for details.

This project is part of my capstone work at DePauw University.

## Support

For support and questions:
- Create an issue in the repository
- Check the documentation
- Review the API endpoints

## Future Enhancements

- **Real-time Chat**: WebSocket integration
- **File Processing**: Advanced document analysis
- **AI Integration**: GPT/Claude API integration
- **Mobile App**: React Native application
- **Analytics**: User behavior tracking
- **Notifications**: Push notification system

---

**MediVise** - Empowering healthcare with AI technology
