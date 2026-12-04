from sqlalchemy import Column, Integer, String, Text, DateTime, ForeignKey, Boolean
from sqlalchemy.orm import relationship
from backend.app.database.session import Base, utc_now

class CommunitySupport(Base):
    __tablename__ = "community_supports"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    complaint_id = Column(Integer, ForeignKey("complaints.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    created_at = Column(DateTime, default=utc_now)

    # Relationships
    complaint = relationship("Complaint", back_populates="community_supports")
    user = relationship("User", back_populates="community_supports")

class CommunityComment(Base):
    __tablename__ = "community_comments"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    complaint_id = Column(Integer, ForeignKey("complaints.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    comment = Column(Text, nullable=False)
    is_official_response = Column(Boolean, default=False)
    created_at = Column(DateTime, default=utc_now)

    # Relationships
    complaint = relationship("Complaint", back_populates="community_comments")
    user = relationship("User", back_populates="community_comments")