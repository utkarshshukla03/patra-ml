"""
Flask API Server for Patra ML Recommendations
============================================

This server provides ML-powered user recommendations and handles user interactions
for the Patra dating app using Firebase real-time data.

Endpoints:
- GET /api/recommendations/<user_id> - Get ML recommendations for a user
- POST /api/interaction - Record user interaction (like/dislike/superlike)
- GET /api/health - Health check endpoint
"""

from flask import Flask, request, jsonify
from flask_cors import CORS
import os
import sys
import threading
import pandas as pd
import logging
from typing import Dict, List, Any
import traceback

# Add production directory to path
sys.path.append(os.path.join(os.path.dirname(__file__), 'production'))

try:
    from production.main import generate_user_feed, record_interaction, get_user_recommendations, initialize_firebase
    from production.logger import get_logger
    from production.firebase_service import get_firebase_service
except ImportError as e:
    print(f"Error importing ML modules: {e}")
    print("Make sure the production modules are properly installed")
    sys.exit(1)

app = Flask(__name__)
CORS(app)  # Enable CORS for Flutter web app

# Setup logging
logging.basicConfig(level=logging.INFO)
logger = get_logger(__name__)

def _resolve_service_account_path() -> str | None:
    """Resolve Firebase service account path reliably across cwd/reloader changes."""
    env_path = os.getenv('FIREBASE_SERVICE_ACCOUNT_PATH')
    base_dir = os.path.dirname(os.path.abspath(__file__))

    candidate_paths: List[str] = []
    if env_path:
        candidate_paths.append(env_path)
        if not os.path.isabs(env_path):
            candidate_paths.append(os.path.join(base_dir, env_path))

    candidate_paths.extend([
        os.path.join(base_dir, 'firebase-service-account.json'),
        os.path.join(base_dir, 'firebase-adminsdk.json'),
    ])

    for path in candidate_paths:
        if path and os.path.exists(path):
            return path
    return None


# Initialize Firebase
service_account_path = _resolve_service_account_path()
firebase_initialized = initialize_firebase(service_account_path)

if service_account_path:
    logger.info(f"Using Firebase service account: {service_account_path}")
else:
    logger.warning(
        "No Firebase service account file found. Falling back to default credentials."
    )

if not firebase_initialized:
    logger.warning("Firebase initialization failed - some features may not work")


def _warm_up_bio_model():
    """Load the bio model in the background so the port opens immediately on startup."""
    try:
        from production.bio_match import warm_up
        warm_up()
    except Exception as e:
        logger.warning(f"Bio model warm-up failed (bio matching will retry on first request): {e}")


threading.Thread(target=_warm_up_bio_model, daemon=True).start()


@app.route('/api/ping', methods=['GET'])
def ping():
    """Cheap liveness check (no Firestore reads) - use this for uptime monitors / health checks."""
    return jsonify({'status': 'ok'})


@app.route('/api/health', methods=['GET'])
def health_check():
    """Health check endpoint"""
    try:
        firebase_service = get_firebase_service()
        firebase_status = firebase_service.is_connected()
        health_warning = None
        
        # Test Firebase connectivity
        user_count = 0
        if firebase_status:
            try:
                users_df = firebase_service.get_all_users()
                user_count = len(users_df)
            except Exception as e:
                health_warning = f"Connected to Firebase but failed to read users: {e}"
        
        return jsonify({
            'status': 'healthy' if firebase_status else 'degraded',
            'message': 'Patra ML API is running',
            'version': '2.0.0',
            'firebase_connected': firebase_status,
            'users_in_database': user_count,
            'warning': health_warning,
            'features': {
                'ml_recommendations': firebase_status,
                'interaction_tracking': firebase_status,
                'real_time_data': firebase_status
            }
        })
    except Exception as e:
        logger.error(f"Health check failed: {e}")
        return jsonify({
            'status': 'unhealthy',
            'message': 'API health check failed',
            'error': str(e)
        }), 500

@app.route('/api/recommendations/<user_id>', methods=['GET'])
def get_recommendations(user_id: str):
    """
    Get ML-powered recommendations for a user using Firebase data
    
    Args:
        user_id: The ID of the user to get recommendations for
        
    Query Parameters:
        count: Number of recommendations to return (default: 10)
    """
    try:
        # Check Firebase connection
        firebase_service = get_firebase_service()
        if not firebase_service.is_connected():
            return jsonify({
                'success': False,
                'error': 'Service unavailable',
                'message': 'Firebase connection not available'
            }), 503
        
        # Get count from query params
        count = int(request.args.get('count', 10))
        count = min(count, 50)  # Maximum 50 recommendations
        
        logger.info(f"🤖 ML API: Getting recommendations for user {user_id}, count: {count}")
        
        # Generate recommendations using Firebase ML backend
        recommendations = get_user_recommendations(user_id, count)
        
        # Enhanced logging for debugging
        if recommendations:
            logger.info(f"🎯 ML API: Generated {len(recommendations)} recommendations for user {user_id}")
            logger.info("📊 TOP RECOMMENDATIONS:")
            for i, rec in enumerate(recommendations[:10]):  # Log first 10 recommendations
                logger.info(f"   #{i+1}: User {rec.get('user_id', 'Unknown')}")
                logger.info(f"        💯 Compatibility: {rec.get('compatibility_score', 'N/A')}")
                logger.info(f"        🎪 Age Score: {rec.get('age_score', 'N/A')}")
                logger.info(f"        📍 Location Score: {rec.get('location_score', 'N/A')}")
                logger.info(f"        💝 Interest Score: {rec.get('interest_score', 'N/A')}")
        else:
            logger.info(f"⚠️  ML API: No recommendations generated for user {user_id}")
        
        if not recommendations:
            # Try to check if user exists
            user_data = firebase_service.get_user_by_id(user_id)
            if not user_data:
                return jsonify({
                    'success': False,
                    'error': 'User not found',
                    'message': f'User {user_id} not found in database'
                }), 404
            else:
                # User exists but no recommendations available
                return jsonify({
                    'success': True,
                    'user_id': user_id,
                    'count': 0,
                    'recommendations': [],
                    'message': 'No recommendations available for this user'
                })
        
        logger.info(f"✅ ML API: Successfully returning {len(recommendations)} recommendations for user {user_id}")
        
        return jsonify({
            'success': True,
            'user_id': user_id,
            'count': len(recommendations),
            'recommendations': recommendations,
            'generated_at': pd.Timestamp.now().isoformat(),
            'ml_version': '2.0.0'
        })
        
    except ValueError as e:
        logger.error(f"Invalid input: {e}")
        return jsonify({
            'success': False,
            'error': 'Invalid input',
            'message': str(e)
        }), 400
        
    except Exception as e:
        logger.error(f"Error generating recommendations: {e}")
        logger.error(traceback.format_exc())
        return jsonify({
            'success': False,
            'error': 'Internal server error',
            'message': 'Failed to generate recommendations'
        }), 500

@app.route('/api/interaction', methods=['POST'])
def record_user_interaction():
    """
    Record a user interaction (like, dislike, superlike) to Firebase
    
    Expected JSON payload:
    {
        "user_id": "user123",
        "target_id": "user456", 
        "action": "like|dislike|superlike"
    }
    """
    try:
        # Check Firebase connection
        firebase_service = get_firebase_service()
        if not firebase_service.is_connected():
            return jsonify({
                'success': False,
                'error': 'Service unavailable',
                'message': 'Firebase connection not available'
            }), 503
        
        data = request.get_json()
        
        if not data:
            return jsonify({
                'success': False,
                'error': 'Invalid request',
                'message': 'JSON payload required'
            }), 400
        
        user_id = data.get('user_id')
        target_id = data.get('target_id')
        action = data.get('action')
        
        # Validate required fields
        if not all([user_id, target_id, action]):
            return jsonify({
                'success': False,
                'error': 'Missing fields',
                'message': 'user_id, target_id, and action are required'
            }), 400
        
        # Validate action
        if action not in ['like', 'dislike', 'superlike']:
            return jsonify({
                'success': False,
                'error': 'Invalid action',
                'message': 'action must be one of: like, dislike, superlike'
            }), 400
        
        logger.info(f"Recording interaction: {user_id} -> {target_id} ({action})")
        
        # Record the interaction using Firebase ML backend
        success = record_interaction(user_id, target_id, action)
        
        if success:
            return jsonify({
                'success': True,
                'message': 'Interaction recorded successfully',
                'user_id': user_id,
                'target_id': target_id,
                'action': action,
                'recorded_at': pd.Timestamp.now().isoformat()
            })
        else:
            return jsonify({
                'success': False,
                'error': 'Recording failed',
                'message': 'Failed to record interaction'
            }), 500
        
    except Exception as e:
        logger.error(f"Error recording interaction: {e}")
        logger.error(traceback.format_exc())
        return jsonify({
            'success': False,
            'error': 'Internal server error',
            'message': 'Failed to record interaction'
        }), 500

if __name__ == '__main__':
    debug_mode = os.getenv('FLASK_ENV') == 'development'
    port = int(os.getenv('PORT', 5000))
    
    logger.info(f"Starting Patra ML API server on port {port}")
    logger.info(f"Debug mode: {debug_mode}")
    logger.info(f"Firebase initialized: {firebase_initialized}")
    
    app.run(host='0.0.0.0', port=port, debug=debug_mode)