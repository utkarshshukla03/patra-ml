"""
main.py
-------
Purpose:
    Central orchestrator for Patra ML backend with Firebase integration.
    Calls all modules in sequence to generate recommendations,
    apply interactions, update Elo, and provide final feed using real-time data.
"""

import argparse
import pandas as pd
from typing import Optional, List, Dict

from production.logger import get_logger
from production.firebase_service import get_firebase_service, initialize_firebase_service
from production.data_match_firebase import get_top_matches, prepare_candidate_pool
from production.bio_match import bio_similarity_scores
from production.config_loader import load_config
from production.reject_superlike_like import adjust_candidate_scores, update_user_interactions
from production.elo_update import process_interaction_firebase, get_elo_scores_firebase
import os

# Bio matching: share of the score that comes from bio similarity (settings.yaml weights.bio)
BIO_MATCHING_ENABLED = os.getenv("BIO_MATCHING_ENABLED", "true").lower() != "false"
BIO_WEIGHT = float(load_config().get("weights", {}).get("bio", 0.23))
BIO_CANDIDATE_POOL = int(os.getenv("BIO_CANDIDATE_POOL", "50"))

# -------------------- INIT --------------------
logger = get_logger(__name__)

def initialize_firebase(service_account_path: Optional[str] = None):
    """Initialize Firebase service"""
    firebase_service = get_firebase_service()
    success = firebase_service.initialize(service_account_path)
    
    if not success:
        logger.error("Failed to connect to Firebase")
        return False
    
    logger.info("Firebase service initialized successfully")
    return True


# -------------------- CORE FUNCTIONS --------------------
def generate_user_feed(user_id: str, top_n: int = 10) -> pd.DataFrame:
    """
    Generate top recommendations for a given user using Firebase data.
    Combines base features, bio similarity, interaction weights, and Elo.
    """
    try:
        logger.info(f"Generating feed for user {user_id} (top {top_n})")
        
        # 1. Get base matches from Firebase (a wider pool so bio similarity can re-rank it)
        pool_size = max(top_n * 2, BIO_CANDIDATE_POOL)
        base_matches = get_top_matches(user_id, top_n=pool_size, use_swipe_logs=True)
        if base_matches.empty:
            logger.warning(f"No base matches found for user {user_id}")
            return pd.DataFrame()

        # 1b. Blend in bio similarity
        base_matches = apply_bio_scores(user_id, base_matches)

        # 2. Apply interaction weights (if implemented)
        try:
            weighted_matches = adjust_candidate_scores(user_id, base_matches)
        except:
            logger.warning("Interaction weighting not available, using base scores")
            weighted_matches = base_matches
        
        # 3. Apply Elo scores (if implemented)
        try:
            elo_enhanced = apply_elo_scores_firebase(weighted_matches)
        except:
            logger.warning("Elo scoring not available, using weighted scores")
            elo_enhanced = weighted_matches
        
        # 4. Final ranking and selection
        # (apply_elo_scores_firebase already adds 'final_score'; renaming 'score' too
        #  would create a duplicate column)
        final_feed = elo_enhanced.head(top_n).copy()
        if 'final_score' not in final_feed.columns:
            final_feed['final_score'] = final_feed['score']
        
        logger.info(f"Generated feed with {len(final_feed)} recommendations for user {user_id}")
        return final_feed
        
    except Exception as e:
        logger.error(f"Error generating feed for user {user_id}: {e}")
        return pd.DataFrame()


def record_interaction(user_id: str, target_id: str, action: str) -> bool:
    """
    Record a user interaction and update Firebase accordingly.
    
    Args:
        user_id: ID of the user performing the action
        target_id: ID of the target user
        action: Type of action ('like', 'dislike', 'superlike')
        
    Returns:
        True if successful, False otherwise
    """
    try:
        logger.info(f"Recording interaction: {user_id} -> {target_id} ({action})")
        
        # Save interaction to Firebase
        firebase_service = get_firebase_service()
        success = firebase_service.save_interaction(user_id, target_id, action)
        
        if success:
            # Update Elo if available
            try:
                process_interaction_firebase(user_id, target_id, action)
            except:
                logger.warning("Elo update not available")
            
            # Update interaction weights if available
            try:
                update_user_interactions(user_id, target_id, action)
            except:
                logger.warning("Interaction weight update not available")
                
            logger.info(f"Successfully recorded interaction: {user_id} -> {target_id} ({action})")
            return True
        
        return False
        
    except Exception as e:
        logger.error(f"Error recording interaction: {e}")
        return False


def apply_bio_scores(user_id: str, matches_df: pd.DataFrame) -> pd.DataFrame:
    """
    Blend bio similarity into 'score':  score = (1 - BIO_WEIGHT) * base_score + BIO_WEIGHT * bio_score

    Adds 'base_score' and 'bio_score' columns. Candidates without a bio get bio_score 0.
    If the user has no bio, or anything fails, the base score is kept unchanged.
    """
    df = matches_df.copy()
    df['base_score'] = df['score']
    df['bio_score'] = 0.0

    if not BIO_MATCHING_ENABLED or 'bio' not in df.columns:
        return df

    try:
        user = get_firebase_service().get_user_by_id(user_id) or {}
        candidate_bios = dict(zip(df['user_id'], df['bio']))
        similarities = bio_similarity_scores(user_id, user.get('bio', ''), candidate_bios)
        if not similarities:
            logger.info(f"User {user_id} has no bio - using profile score only")
            return df

        df['bio_score'] = df['user_id'].map(similarities).fillna(0.0)
        df['score'] = (1 - BIO_WEIGHT) * df['base_score'] + BIO_WEIGHT * df['bio_score']
        df = df.sort_values('score', ascending=False).reset_index(drop=True)
        logger.info(f"Applied bio similarity to {len(similarities)} candidates for user {user_id}")
    except Exception as e:
        logger.warning(f"Bio matching failed, using profile score only: {e}")
        df['score'] = df['base_score']
        df['bio_score'] = 0.0

    return df


def apply_elo_scores_firebase(matches_df: pd.DataFrame) -> pd.DataFrame:
    """
    Apply Elo scores to matches (placeholder implementation)
    
    Args:
        matches_df: DataFrame with match data
        
    Returns:
        DataFrame with Elo scores applied
    """
    try:
        # For now, just add a default Elo score
        matches_df = matches_df.copy()
        matches_df['elo_score'] = 1500  # Default Elo
        
        # Combine with existing score
        matches_df['final_score'] = (
            0.7 * matches_df['score'] + 
            0.3 * (matches_df['elo_score'] / 3000)  # Normalize Elo to 0-1 range
        )
        
        return matches_df.sort_values('final_score', ascending=False)
        
    except Exception as e:
        logger.error(f"Error applying Elo scores: {e}")
        return matches_df


def get_user_recommendations(user_id: str, count: int = 10) -> List[Dict]:
    """
    Get formatted recommendations for API response
    
    Args:
        user_id: User ID to get recommendations for
        count: Number of recommendations to return
        
    Returns:
        List of recommendation dictionaries
    """
    try:
        feed_df = generate_user_feed(user_id, top_n=count)
        
        if feed_df.empty:
            return []
        
        recommendations = []
        for rank, (_, row) in enumerate(feed_df.iterrows(), start=1):
            recommendations.append({
                'user_id': row['user_id'],
                'name': row.get('name', 'Unknown'),
                'gender': row.get('gender', ''),
                'score': float(row.get('final_score', row.get('score', 0))),
                'bio_score': round(float(row.get('bio_score', 0.0)), 4),
                'rank': rank
            })
        
        return recommendations
        
    except Exception as e:
        logger.error(f"Error getting user recommendations: {e}")
        return []
    
    logger.info(f"Recorded interaction: {user_id} -> {target_id} [{action}]")


# -------------------- CLI / RUNNER --------------------
def main():
    parser = argparse.ArgumentParser(description="Patra ML Backend Main Orchestrator")
    parser.add_argument("--user_id", type=str, required=True, help="Active user ID")
    parser.add_argument("--top_n", type=int, default=None, help="Number of recommendations")
    parser.add_argument("--interact", nargs=2, metavar=("TARGET_ID", "ACTION"),
                        help="Optional: record an interaction (e.g., U002 like)")

    args = parser.parse_args()

    user_id = args.user_id

    # Record interaction if provided
    if args.interact:
        target_id, action = args.interact
        record_interaction(user_id, target_id, action)

    # Generate final feed
    feed = generate_user_feed(user_id, top_n=args.top_n)
    print("\nTop Recommendations:")
    print(feed.to_string(index=False))


# -------------------- ENTRY POINT --------------------
if __name__ == "__main__":
    main()
