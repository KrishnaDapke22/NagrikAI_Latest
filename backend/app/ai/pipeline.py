import os
import re
import joblib
import numpy as np
from typing import Dict, Any, List, Optional
from backend.app.ai.llm_service import llm_service
from backend.app.ai.multilingual import detect_language, normalize_and_translate
from backend.app.services.geocoding_service import extract_location_from_text, geocode_location
from backend.app.services.department_service import CATEGORY_TO_DEPT_MAP
from ml.inference.duplicate_detector import duplicate_detector

class CivicAIPipeline:
    def __init__(self):
        models_dir = os.path.join(os.path.dirname(__file__), "..", "..", "..", "models")
        self.models_loaded = True
        self.load_errors: List[str] = []

        def _load(name: str):
            path = os.path.join(models_dir, name)
            try:
                return joblib.load(path)
            except Exception as exc:
                self.models_loaded = False
                self.load_errors.append(f"{name}: {exc}")
                return None

        # Load models safely
        self.cat_tfidf = _load("category_tfidf.joblib")
        self.cat_clf = _load("category_classifier.joblib")
        self.subcat_clf = _load("subcategory_classifier.joblib")

        self.sent_tfidf = _load("sentiment_tfidf.joblib")
        self.sent_clf = _load("sentiment_classifier.joblib")

        self.sev_clf = _load("severity_model.joblib")

        self.pri_clf = _load("priority_model.joblib")
        self.pri_features = _load("priority_feature_names.joblib")
        self.pri_explainer = _load("priority_explainer.joblib")

        self.res_reg = _load("resolution_model.joblib")

    def detect_language(self, text: str) -> str:
        return detect_language(text)

    def _fallback_rule_category(self, norm_text: str) -> tuple[str, str]:
        low = norm_text.lower()
        if any(k in low for k in ["water", "pipe", "leak", "tap"]):
            return "Water", "Water Leakage"
        if any(k in low for k in ["electric", "light", "wire", "power", "transformer"]):
            return "Electricity", "Street Light"
        if any(k in low for k in ["pothole", "road", "asphalt", "footpath"]):
            return "Roads", "Pothole"
        if any(k in low for k in ["garbage", "waste", "dustbin", "dump", "smell"]):
            return "Sanitation", "Garbage Accumulation"
        if any(k in low for k in ["drain", "sewage", "manhole", "flood"]):
            return "Drainage", "Blocked Drain"
        if any(k in low for k in ["traffic", "signal", "bus"]):
            return "Traffic", "Traffic Signal"
        if any(k in low for k in ["fire", "shock", "accident", "stray", "hazard"]):
            return "Public Safety", "Public Hazard"
        return "General Administration", "General Civic Grievance"

    def analyze_complaint(
        self,
        complaint_text: str,
        title: Optional[str] = None,
        location_override: Optional[str] = None,
        existing_complaints: Optional[List[Dict[str, Any]]] = None
    ) -> Dict[str, Any]:
        """
        Runs the end-to-end AI/ML analysis pipeline with multilingual processing
        and resilient fallback if any ML artifact is unavailable.
        """
        full_text = f"{title or ''} {complaint_text or ''}".strip()
        if not full_text:
            raise ValueError("Complaint text cannot be empty for AI analysis.")

        language = self.detect_language(full_text)

        # Normalize and translate multilingual input (Marathi / Hindi -> English representation)
        norm_text, translated_summary, ml_safety_hazard, ml_people_affected, ml_days_unresolved = normalize_and_translate(full_text, language)

        # Safety Indicator & People affected heuristic merged across English & Devanagari signals
        safety_keywords = ["fire", "spark", "accident", "shock", "danger", "unsafe", "open manhole", "hazard", "attack", "bite", "death", "collapse", "injury", "live wire", "broken pole"]
        eng_safety = 1 if any(kw in full_text.lower() for kw in safety_keywords) else 0
        has_safety_hazard = 1 if (ml_safety_hazard or eng_safety) else 0

        eng_people = 25
        low_full = full_text.lower()
        if any(w in low_full for w in ["school", "hospital", "market", "junction", "station", "chowk"]):
            eng_people = 150
        if any(w in low_full for w in ["thousands", "entire", "all residents", "whole area"]):
            eng_people = 350
        people_affected = max(ml_people_affected, eng_people)

        days_match = re.search(r"(\d+)\s+days?", full_text, re.IGNORECASE)
        days_unresolved = int(days_match.group(1)) if days_match else ml_days_unresolved

        # 1-3. Category, Subcategory, Sentiment (with fallback if models unavailable)
        used_fallback = False
        if self.cat_tfidf is not None and self.cat_clf is not None and self.subcat_clf is not None:
            vec_cat = self.cat_tfidf.transform([norm_text])
            cat_probs = self.cat_clf.predict_proba(vec_cat)[0]
            cat_idx = int(np.argmax(cat_probs))
            category = self.cat_clf.classes_[cat_idx]
            category_confidence = round(float(cat_probs[cat_idx]), 3)

            sub_probs = self.subcat_clf.predict_proba(vec_cat)[0]
            sub_idx = int(np.argmax(sub_probs))
            subcategory = self.subcat_clf.classes_[sub_idx]
            subcategory_confidence = round(float(sub_probs[sub_idx]), 3)
        else:
            used_fallback = True
            vec_cat = None
            category, subcategory = self._fallback_rule_category(norm_text)
            category_confidence = 0.50
            subcategory_confidence = 0.45

        if self.sent_tfidf is not None and self.sent_clf is not None:
            vec_sent = self.sent_tfidf.transform([norm_text])
            sent_probs = self.sent_clf.predict_proba(vec_sent)[0]
            sent_idx = int(np.argmax(sent_probs))
            sentiment = self.sent_clf.classes_[sent_idx]
            sentiment_confidence = round(float(sent_probs[sent_idx]), 3)
        else:
            used_fallback = True
            sentiment = "Concerned" if has_safety_hazard else "Neutral"
            sentiment_confidence = 0.50

        # 4. Location Extraction
        if location_override and location_override.strip():
            extracted_loc = location_override.strip()
            loc_conf = 1.0
        else:
            extracted_loc, loc_conf = extract_location_from_text(full_text)
            if not extracted_loc and norm_text != full_text:
                extracted_loc, loc_conf = extract_location_from_text(norm_text)

        # 5. Semantic Duplicate Detection
        similar_items, dup_prob, similar_count = duplicate_detector.find_duplicates(
            norm_text, existing_complaints or []
        )

        # 7. Severity Prediction
        if self.sev_clf is not None and vec_cat is not None:
            vec_dense = vec_cat.toarray()
            sev_feat = np.hstack([vec_dense, np.array([[has_safety_hazard, np.log1p(people_affected)]])])
            sev_probs = self.sev_clf.predict_proba(sev_feat)[0]
            sev_idx = int(np.argmax(sev_probs))
            severity = self.sev_clf.classes_[sev_idx]
            severity_confidence = round(float(sev_probs[sev_idx]), 3)
        else:
            used_fallback = True
            severity = "HIGH" if has_safety_hazard else "MEDIUM"
            severity_confidence = 0.50

        # 8. Priority Prediction & Explainability
        sev_map = {"LOW": 1, "MEDIUM": 2, "HIGH": 3, "CRITICAL": 4}
        sent_map = {"Positive": 1, "Neutral": 0, "Concerned": -1, "Negative": -2, "Angry": -3}

        pri_input = np.array([[
            sev_map.get(severity, 2),
            sent_map.get(sentiment, -1),
            has_safety_hazard,
            min(similar_count, 15),
            min(days_unresolved, 14),
            np.log1p(people_affected)
        ]])

        if self.pri_clf is not None:
            pri_probs = self.pri_clf.predict_proba(pri_input)[0]
            pri_idx = int(np.argmax(pri_probs))
            priority = self.pri_clf.classes_[pri_idx]
            priority_confidence = round(float(pri_probs[pri_idx]), 3)
        else:
            used_fallback = True
            priority = "CRITICAL" if has_safety_hazard else ("HIGH" if severity == "HIGH" else "MEDIUM")
            priority_confidence = 0.50

        # SHAP / Feature impact explanation calculation
        explanations = []
        try:
            if self.pri_explainer is None or self.pri_features is None:
                raise RuntimeError("SHAP explainer unavailable")
            shap_values = self.pri_explainer.shap_values(pri_input)
            if isinstance(shap_values, list):
                class_shap = shap_values[pri_idx][0]
            elif len(shap_values.shape) == 3:
                class_shap = shap_values[0, :, pri_idx]
            else:
                class_shap = shap_values[0]

            feat_descriptions = {
                "severity_level": f"Assessed severity is {severity}",
                "sentiment_intensity": f"Citizen sentiment is {sentiment}",
                "safety_hazard": f"Safety hazard keywords identified (+{has_safety_hazard})" if has_safety_hazard else "No acute structural hazard",
                "duplicate_count": f"{similar_count} similar complaints logged nearby",
                "days_unresolved": f"{days_unresolved} days reported unresolved",
                "people_affected_log": f"Public exposure estimate: ~{people_affected} citizens"
            }

            total_abs = sum(abs(v) for v in class_shap) + 1e-6
            for idx, fname in enumerate(self.pri_features):
                val = float(class_shap[idx])
                pct = round((abs(val) / total_abs) * 100, 1)
                direction = "INCREASES_PRIORITY" if val >= 0 else "DECREASES_PRIORITY"
                explanations.append({
                    "feature": fname.replace("_", " ").title(),
                    "impact": pct,
                    "direction": direction,
                    "description": feat_descriptions.get(fname, fname)
                })
            explanations.sort(key=lambda x: x["impact"], reverse=True)
        except Exception:
            explanations = [
                {"feature": "Safety Hazard", "impact": 35.0 if has_safety_hazard else 15.0, "direction": "INCREASES_PRIORITY" if has_safety_hazard else "DECREASES_PRIORITY", "description": "Acute safety hazard identified" if has_safety_hazard else "No acute hazard keyword detected"},
                {"feature": "Severity Level", "impact": 28.0, "direction": "INCREASES_PRIORITY", "description": f"Assessed severity ({severity})"},
                {"feature": "Duplicate Count", "impact": 20.0, "direction": "INCREASES_PRIORITY" if similar_count > 0 else "DECREASES_PRIORITY", "description": f"{similar_count} related complaints"},
                {"feature": "Days Unresolved", "impact": 17.0, "direction": "INCREASES_PRIORITY", "description": f"{days_unresolved} days duration"}
            ]

        # 9. Resolution Time Regression
        cat_map = {
            "Electricity": 1, "Water": 2, "Roads": 3, "Sanitation": 4,
            "Drainage": 5, "Traffic": 6, "Public Safety": 7, "General Administration": 8
        }
        if self.res_reg is not None:
            res_input = np.array([[
                cat_map.get(category, 8),
                sev_map.get(severity, 2),
                sev_map.get(priority, 2),
                days_unresolved,
                has_safety_hazard,
                np.log1p(people_affected)
            ]])
            pred_days = round(float(self.res_reg.predict(res_input)[0]), 1)
            pred_days = max(0.5, pred_days)
        else:
            used_fallback = True
            pred_days = 1.0 if priority == "CRITICAL" else (2.0 if priority == "HIGH" else 3.5)

        # 10. Department Routing
        dept_name = CATEGORY_TO_DEPT_MAP.get(category, "General Administration")

        # 11. Generative AI Recommendations
        recommendation = llm_service.generate_recommendation(
            complaint_title=title or "Public Grievance",
            complaint_desc=complaint_text,
            category=category,
            subcategory=subcategory,
            severity=severity,
            priority=priority,
            location=extracted_loc,
            sentiment=sentiment,
            predicted_days=pred_days,
            similar_count=similar_count
        )

        requires_human_review = bool(used_fallback or category_confidence < 0.60 or priority_confidence < 0.55)

        return {
            "language": language,
            "original_text": full_text,
            "normalized_text": norm_text,
            "translated_text": translated_summary,
            "category": category,
            "category_confidence": category_confidence,
            "subcategory": subcategory,
            "subcategory_confidence": subcategory_confidence,
            "sentiment": sentiment,
            "sentiment_confidence": sentiment_confidence,
            "severity": severity,
            "severity_confidence": severity_confidence,
            "priority": priority,
            "priority_confidence": priority_confidence,
            "duplicate_probability": dup_prob,
            "duplicate_count": similar_count,
            "similar_complaints": similar_items,
            "location_extracted": extracted_loc,
            "location_confidence": loc_conf,
            "department": dept_name,
            "predicted_resolution_days": pred_days,
            "model_version": "fallback-rules" if used_fallback else "v1.1-multilingual",
            "explanations": explanations,
            "recommendation": recommendation,
            "requires_human_review": requires_human_review,
            "confidence_scores": {
                "category": category_confidence,
                "subcategory": subcategory_confidence,
                "sentiment": sentiment_confidence,
                "severity": severity_confidence,
                "priority": priority_confidence
            }
        }

civic_pipeline = CivicAIPipeline()
