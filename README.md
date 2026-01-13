# SLIKWORKS Collaboration Backend

> A FastAPI-based microservice handling authentication, project management, team collaboration, and real-time synchronization for the SLIKWORKS safety engineering platform.

[![Python 3.12](https://img.shields.io/badge/python-3.12-blue.svg)](https://www.python.org/downloads/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115.6-009688.svg)](https://fastapi.tiangolo.com)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)

## 📋 Table of Contents

- [Overview](#overview)
- [Features](#features)
- [Tech Stack](#tech-stack)
- [Getting Started](#getting-started)
- [API Documentation](#api-documentation)
- [WebSocket Events](#websocket-events)
- [Deployment](#deployment)
- [Environment Variables](#environment-variables)
- [Project Structure](#project-structure)

## 🎯 Overview

The Collaboration Backend is a critical microservice in the SLIKWORKS ecosystem that consolidates authentication, project management, and real-time collaboration features. Previously scattered across Next.js API routes, this backend provides a unified, scalable solution for multi-user workflows.

**Key Responsibilities:**
- Supabase JWT authentication and user management
- Project lifecycle management (CRUD operations)
- Team member invitations and role-based access control
- Real-time WebSocket broadcasts for instant UI synchronization
- MongoDB data persistence with async operations

## ✨ Features

### 🔐 Authentication
- **Supabase Integration** - JWT token verification via Supabase Auth API
- **Automatic User Linking** - Maps Supabase users to MongoDB user collection
- **Token-based WebSocket Auth** - Secure WebSocket connections with JWT validation

### 📁 Project Management
- **Full CRUD Operations** - Create, read, update, delete projects
- **Role-Based Access Control** - Admin, Editor, Reviewer roles with granular permissions
- **Owner Management** - Automatic owner assignment with admin privileges
- **Multi-user Support** - Projects accessible by owners and invited members

### 👥 Team Collaboration
- **Member Invitations** - Email-based team invitations with unique tokens
- **Role Management** - Dynamic role changes with last-admin protection
- **Status Tracking** - Pending, accepted, rejected invitation states
- **Member Limits** - Configurable maximum team size (default: 5)

### ⚡ Real-Time Updates
- **WebSocket Rooms** - Project-based connection rooms for targeted broadcasts
- **Event Broadcasting** - Instant notifications for project/member changes
- **Connection Management** - Automatic cleanup and reconnection handling
- **Ping/Pong Keepalive** - Connection health monitoring


## 🛠️ Tech Stack

| Technology | Version | Purpose |
|------------|---------|---------|
| **Python** | 3.12 | Runtime environment |
| **FastAPI** | 0.115.6 | Modern async web framework |
| **Uvicorn** | 0.34.0 | ASGI server with hot reload |
| **Motor** | 3.6.0 | Async MongoDB driver |
| **PyMongo** | 4.9.x | MongoDB object modeling |
| **Pydantic** | 2.x | Data validation & settings |
| **python-socketio** | 5.12.0 | WebSocket server |
| **HTTPX** | 0.28.1 | Async HTTP client (Supabase) |
| **python-jose** | 3.3.0 | JWT token handling |
| **Resend** | 2.6.0 | Email service integration |
| **email-validator** | 2.2.0 | Email validation |

## 🚀 Getting Started

### Prerequisites

- **Python 3.12+** ([Download](https://www.python.org/downloads/))
- **MongoDB** running locally or remote connection
- **Supabase Project** for authentication ([supabase.com](https://supabase.com))
- **Git** for version control

### Installation

1. **Clone the repository:**
```bash
   git clone https://github.com/your-org/slikworks-projectlevel-backend.git
   cd slikworks-projectlevel-backend
```

2. **Create and activate virtual environment:**
```bash
   # Windows
   python -m venv venv
   venv\Scripts\activate
   
   # macOS/Linux
   python3 -m venv venv
   source venv/bin/activate
```

3. **Install dependencies:**
```bash
   pip install --upgrade pip
   pip install -r requirements.txt
```

4. **Configure environment variables:**
   
   Create `.env` file in project root:
```env
   # Environment
   ENVIRONMENT=local
   
   # MongoDB
   MONGODB_URI=mongodb://localhost:27017
   MONGODB_DATABASE=fmea_db
   
   # Supabase Authentication
   SUPABASE_URL=https://your-project.supabase.co
   SUPABASE_JWT_SECRET=your_jwt_secret_here
   SUPABASE_ANON_KEY=your_anon_key_here
   
   # Email Service (Optional)
   RESEND_API_KEY=your_resend_api_key
```

5. **Start MongoDB:**
```bash
   # Windows
   mongod
   
   # macOS (Homebrew)
   brew services start mongodb-community
   
   # Linux (systemd)
   sudo systemctl start mongod
```

6. **Run the development server:**
```bash
   uvicorn app.main:app --reload --port 5002
```

7. **Verify installation:**
   - **Health Check:** [http://localhost:5002/health](http://localhost:5002/health)
   - **API Docs:** [http://localhost:5002/docs](http://localhost:5002/docs)
   - **Root:** [http://localhost:5002](http://localhost:5002)

   Expected response from `/health`:
```json
   {
     "status": "healthy"
   }
```

## 📚 API Documentation

### Authentication

All API endpoints require a valid Supabase JWT token in the `Authorization` header:
```http
Authorization: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...
```

### Projects API

#### Get All Projects
```http
GET /api/v1/projects
```

**Response:**
```json
{
  "projects": [
    {
      "id": "507f1f77bcf86cd799439011",
      "name": "Safety Analysis Project",
      "description": "ISO 26262 compliance analysis",
      "ownerId": "507f191e810c19729de860ea",
      "createdAt": "2026-01-12T10:00:00Z",
      "updatedAt": "2026-01-12T15:30:00Z",
      "hasAnalysis": {
        "fmea": true,
        "fmeda": false,
        "fta": false,
        "sotif": false,
        "hara": true
      },
      "userRole": "admin",
      "isOwner": true
    }
  ],
  "total": 1
}
```

#### Get Single Project
```http
GET /api/v1/projects/{project_id}
```

#### Create Project
```http
POST /api/v1/projects
Content-Type: application/json

{
  "name": "New Safety Project",
  "description": "Optional description"
}
```

#### Update Project
```http
PATCH /api/v1/projects/{project_id}
Content-Type: application/json

{
  "name": "Updated Name",
  "description": "Updated description"
}
```
**Permissions:** Admin or Editor

#### Delete Project
```http
DELETE /api/v1/projects/{project_id}
```
**Permissions:** Owner only

### Members API

#### Get Project Members
```http
GET /api/v1/projects/{project_id}/members
```

**Response:**
```json
{
  "members": [
    {
      "email": "admin@example.com",
      "userId": "507f191e810c19729de860ea",
      "role": "admin",
      "status": "accepted",
      "invitedAt": "2026-01-12T10:00:00Z",
      "acceptedAt": "2026-01-12T10:00:00Z",
      "invitedBy": "507f191e810c19729de860ea"
    }
  ],
  "total": 1,
  "maxMembers": 5
}
```

#### Add Member (Send Invitation)
```http
POST /api/v1/projects/{project_id}/members
Content-Type: application/json

{
  "email": "newmember@example.com",
  "role": "editor"
}
```
**Roles:** `editor` or `reviewer`  
**Permissions:** Admin only

#### Remove Member
```http
DELETE /api/v1/projects/{project_id}/members/{email}
```
**Permissions:** Admin only  
**Protection:** Cannot remove last admin

#### Change Member Role
```http
PATCH /api/v1/projects/{project_id}/members/{email}
Content-Type: application/json

{
  "newRole": "admin"
}
```
**Roles:** `admin`, `editor`, or `reviewer`  
**Permissions:** Admin only  
**Protection:** Cannot demote last admin

### Role Permissions Matrix

| Action | Admin | Editor | Reviewer |
|--------|-------|--------|----------|
| View project | ✅ | ✅ | ✅ |
| Edit project | ✅ | ✅ | ❌ |
| Delete project | ✅ (owner) | ❌ | ❌ |
| View members | ✅ | ✅ | ✅ |
| Invite members | ✅ | ❌ | ❌ |
| Remove members | ✅ | ❌ | ❌ |
| Change roles | ✅ | ❌ | ❌ |

### Interactive Documentation

FastAPI provides interactive API documentation:
- **Swagger UI:** `http://localhost:5002/docs`
- **ReDoc:** `http://localhost:5002/redoc`


## 🔌 WebSocket Events

### Connection

**Endpoint:**
```
ws://localhost:5002/api/v1/projects/ws/{project_id}?token={jwt_token}
```

**Authentication:** JWT token passed as query parameter

**Connection Flow:**
1. Client connects with valid JWT token
2. Server verifies token with Supabase
3. Server checks user has project access
4. Client added to project room
5. Server sends `connection:success` event

### Client → Server Events

#### Ping (Keepalive)
```json
{
  "type": "ping",
  "timestamp": "2026-01-12T15:30:00Z"
}
```

**Response:**
```json
{
  "type": "pong",
  "timestamp": "2026-01-12T15:30:00Z"
}
```

### Server → Client Events

#### Connection Success
```json
{
  "type": "connection:success",
  "data": {
    "project_id": "507f1f77bcf86cd799439011",
    "message": "Connected to project"
  }
}
```

#### Project Updated
```json
{
  "type": "project:updated",
  "data": {
    "projectId": "507f1f77bcf86cd799439011",
    "name": "Updated Project Name",
    "description": "New description",
    "updatedBy": "user@example.com",
    "updatedAt": "2026-01-12T15:30:00Z"
  }
}
```

#### Project Deleted
```json
{
  "type": "project:deleted",
  "data": {
    "projectId": "507f1f77bcf86cd799439011",
    "deletedBy": "owner@example.com"
  }
}
```

#### Member Added
```json
{
  "type": "member:added",
  "data": {
    "projectId": "507f1f77bcf86cd799439011",
    "member": {
      "email": "newmember@example.com",
      "role": "editor",
      "status": "pending"
    },
    "invitedBy": "admin@example.com"
  }
}
```

#### Member Removed
```json
{
  "type": "member:removed",
  "data": {
    "projectId": "507f1f77bcf86cd799439011",
    "email": "removed@example.com",
    "removedBy": "admin@example.com"
  }
}
```

#### Member Role Changed
```json
{
  "type": "member:role_changed",
  "data": {
    "projectId": "507f1f77bcf86cd799439011",
    "email": "member@example.com",
    "newRole": "admin",
    "changedBy": "admin@example.com"
  }
}
```

### Frontend Integration Example
```javascript
// Connect to WebSocket
const token = "your-supabase-jwt-token";
const projectId = "507f1f77bcf86cd799439011";
const ws = new WebSocket(
  `ws://localhost:5002/api/v1/projects/ws/${projectId}?token=${token}`
);

// Listen for events
ws.onmessage = (event) => {
  const message = JSON.parse(event.data);
  
  switch (message.type) {
    case "connection:success":
      console.log("✅ Connected to project");
      break;
      
    case "project:updated":
      updateProjectUI(message.data);
      break;
      
    case "member:added":
      addMemberToUI(message.data.member);
      break;
      
    case "member:removed":
      removeMemberFromUI(message.data.email);
      break;
      
    case "member:role_changed":
      updateMemberRole(message.data.email, message.data.newRole);
      break;
  }
};

// Send keepalive ping every 30 seconds
setInterval(() => {
  ws.send(JSON.stringify({
    type: "ping",
    timestamp: new Date().toISOString()
  }));
}, 30000);
```


## 🚢 Deployment

### Railway Deployment

This service is designed for deployment on [Railway](https://railway.app).

#### Preview Environment

1. **Push to feature branch:**
```bash
   git checkout -b feature/collaboration
   git push origin feature/collaboration
```

2. **Create Railway service:**
   - Go to Railway dashboard
   - Click "New Project" → "Deploy from GitHub repo"
   - Select repository and `feature/collaboration` branch

3. **Configure environment variables:**
```env
   ENVIRONMENT=preview
   MONGODB_URI=<shared-mongodb-connection-string>
   MONGODB_DATABASE=fmea_db_preview
   SUPABASE_URL=https://vtrfekobfljbubletozj.supabase.co
   SUPABASE_JWT_SECRET=<your-secret>
   SUPABASE_ANON_KEY=<your-key>
   RESEND_API_KEY=<your-key>
```

4. **Set start command in Settings:**
```bash
   uvicorn app.main:app --host 0.0.0.0 --port $PORT
```

5. **Set healthcheck:**
   - Path: `/health`
   - Timeout: 100 seconds

6. **Deploy and get URL:**
   Railway will provide a URL like:
```
   https://slikworks-collaboration-backend-preview.up.railway.app
```

#### Production Environment

Same process as preview, but:
- Deploy from `main` branch
- Set `ENVIRONMENT=production`
- Set `MONGODB_DATABASE=fmea_db`
- Use production MongoDB connection string

### Verification

After deployment, test these endpoints:
```bash
# Health check
curl https://your-url.up.railway.app/health

# API documentation
https://your-url.up.railway.app/docs
```

## 🔧 Environment Variables

### Required Variables

| Variable | Description | Example |
|----------|-------------|---------|
| `ENVIRONMENT` | Deployment environment | `local`, `preview`, `production` |
| `MONGODB_URI` | MongoDB connection string | `mongodb://user:pass@host:port` |
| `MONGODB_DATABASE` | Database name | `fmea_db` or `fmea_db_preview` |
| `SUPABASE_URL` | Supabase project URL | `https://xxx.supabase.co` |
| `SUPABASE_JWT_SECRET` | Supabase JWT secret | See Supabase settings |
| `SUPABASE_ANON_KEY` | Supabase anonymous key | See Supabase settings |

### Optional Variables

| Variable | Description | Default |
|----------|-------------|---------|
| `RESEND_API_KEY` | Resend email service key | - |
| `CORS_ORIGINS` | Additional CORS origins | Auto-configured |
| `PORT` | Server port | `5002` (Railway auto-sets) |
| `HOST` | Server host | `0.0.0.0` |

### Environment-specific CORS

CORS origins are automatically configured based on `ENVIRONMENT`:

**Local:**
- `http://localhost:3000`
- `http://localhost:3001`

**Preview:**
- Local origins +
- `https://slikworks-frontend.vercel.app`
- `https://slikworks-frontend-git-develop-*.vercel.app`
- `https://*.vercel.app`

**Production:**
- Local origins +
- `https://slikworks.app`
- `https://www.slikworks.app`

### Getting Supabase Credentials

1. Go to your Supabase project dashboard
2. Navigate to **Settings** → **API**
3. Copy:
   - **Project URL** → `SUPABASE_URL`
   - **anon/public key** → `SUPABASE_ANON_KEY`
   - **JWT Secret** → `SUPABASE_JWT_SECRET`



## 📁 Project Structure
```
slikworks-projectlevel-backend/
├── app/
│   ├── __init__.py              # Package initialization
│   ├── main.py                  # FastAPI application entry point
│   ├── config.py                # Environment-aware configuration
│   ├── db.py                    # MongoDB connection management
│   │
│   ├── api/                     # API routes
│   │   ├── __init__.py
│   │   └── v1/
│   │       ├── __init__.py
│   │       ├── projects.py      # Project CRUD endpoints
│   │       ├── members.py       # Member management endpoints
│   │       └── websocket.py     # WebSocket connection & broadcasting
│   │
│   ├── models/                  # Pydantic models
│   │   ├── __init__.py
│   │   ├── project.py           # Project request/response schemas
│   │   └── member.py            # Member request/response schemas
│   │
│   ├── middleware/              # Custom middleware
│   │   ├── __init__.py
│   │   └── auth.py              # Supabase JWT verification
│   │
│   └── services/                # Business logic services
│       ├── __init__.py
│       └── email.py             # Email service (future)
│
├── venv/                        # Virtual environment (not in repo)
├── .env                         # Environment variables (not in repo)
├── .env.example                 # Environment template
├── .gitignore                   # Git ignore rules
├── requirements.txt             # Python dependencies
└── README.md                    # This file
```

### Key Files

- **`app/main.py`** - FastAPI app initialization, middleware, route registration
- **`app/config.py`** - Settings management with environment detection
- **`app/db.py`** - MongoDB connection lifecycle
- **`app/api/v1/websocket.py`** - ConnectionManager class and WebSocket endpoint
- **`app/middleware/auth.py`** - Supabase authentication dependency

## 💻 Development

### Running Locally
```bash
# Activate virtual environment
source venv/bin/activate  # macOS/Linux
venv\Scripts\activate     # Windows

# Start MongoDB
mongod

# Run with hot reload
uvicorn app.main:app --reload --port 5002

# Run with specific host
uvicorn app.main:app --reload --host 0.0.0.0 --port 5002
```

### Testing Endpoints

**Using curl:**
```bash
# Health check
curl http://localhost:5002/health

# Get all projects (requires auth token)
curl -H "Authorization: Bearer YOUR_TOKEN" \
  http://localhost:5002/api/v1/projects

# Create project
curl -X POST \
  -H "Authorization: Bearer YOUR_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"name": "Test Project", "description": "Testing"}' \
  http://localhost:5002/api/v1/projects
```

**Using Python:**
```python
import httpx
import asyncio

async def test_api():
    token = "your-supabase-token"
    headers = {"Authorization": f"Bearer {token}"}

    async with httpx.AsyncClient() as client:
        # Get projects
        response = await client.get(
            "http://localhost:5002/api/v1/projects",
            headers=headers
        )
        print(response.json())
        
        # Create project
        response = await client.post(
            "http://localhost:5002/api/v1/projects",
            headers=headers,
            json={"name": "New Project", "description": "Test"}
        )
        print(response.json())

asyncio.run(test_api())
```

### Logging

The application logs important events:
```python
import logging

logger = logging.getLogger(__name__)

# Log levels
logger.info("✅ Operation successful")
logger.warning("⚠️ Warning message")
logger.error("❌ Error occurred")
```

**View logs in Railway:**
- Go to your service
- Click "Deployments" tab
- Select a deployment
- View real-time logs

## 🤝 Contributing

1. Fork the repository
2. Create a feature branch (`git checkout -b feature/amazing-feature`)
3. Commit your changes (`git commit -m 'Add amazing feature'`)
4. Push to the branch (`git push origin feature/amazing-feature`)
5. Open a Pull Request

## 📝 License

This project is licensed under the MIT License.

## 🔗 Related Services

- **Frontend:** [slikworks-frontend](https://github.com/your-org/slikworks-frontend)
- **FMEA Backend:** [FMEA_backend](https://github.com/your-org/FMEA_backend)
- **FMEDA Backend:** [slikworks-fmeda-backend](https://github.com/your-org/slikworks-fmeda-backend)

## 📞 Support

For issues and questions:
- Create an issue in the GitHub repository
- Contact the development team

---

**Built by the SafeLink Innovations Team**