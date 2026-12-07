import os, json, re, io
from operator import or_, and_
from typing import Union

from flask import Blueprint, render_template, request, flash, jsonify, Flask, url_for, session, current_app, send_from_directory, Response, send_file
from flask_login import login_required, current_user
from sqlalchemy import asc, desc, distinct, table, func, case, cast, Integer
from sqlalchemy.orm import aliased
from werkzeug.security import generate_password_hash, check_password_hash

import random, string, requests
import pytz, calendar
from werkzeug.utils import secure_filename
from collections import Counter

manila_tz = pytz.timezone("Asia/Manila")
from dotenv import load_dotenv

from . import db
from datetime import datetime, timedelta
from .models import Users, Department, PurchaseRequests, PurchaseOrder, Notification, Vehicles, DriverCrew, FuelRequisitionRecords, Company

#for openExel
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter
from openpyxl.utils.cell import coordinate_from_string


plt = ""  # empty this var when on live website
post_per_page = 200

api_handles = Blueprint('api_handles', __name__)

app = Flask(__name__)

CONFIG_DATA = {}  # Stores Global Config Data
load_dotenv()


@api_handles.route('/dummy', methods=['GET', 'POST'])
def dum():
    return {"type": "success", "message": "Message test" } 
    page = 'home'

   
@api_handles.route('/get_server_time', methods=['GET', 'POST'])
def get_server_time_():
    mtime = manila_time()

    formatted_time = mtime.strftime("%Y-%m-%d %H:%M:%S %Z")
    
    return jsonify({
        "type": "success", 
        "message": formatted_time
    })


    
def manila_time():
    return datetime.now(pytz.timezone("Asia/Manila"))


# ================================
# Users Section
# ================================
@api_handles.route('/user_list', methods=['POST', 'GET'])
def list_users():
    try:
        current_page = int(request.form.get("page") or 1)
    except ValueError:
        current_page = 1

    token = request.form.get("token") or 0
    per_page = 40
    
    query = Users.query.outerjoin(Company, Users.company_id == Company.id)


    # Filters
    filters_raw = request.form.get("filters")
    if filters_raw:
        try:
            filters = json.loads(filters_raw)

            if 'status' in filters and filters['status']:
                query = query.filter(Users.status == filters['status'])

            if 'level' in filters and str(filters['level']).isdigit():
                query = query.filter(Users.level == int(filters['level']))

            if 'type' in filters and filters['type']:
                query = query.filter(Users.type == filters['type'])

        except json.JSONDecodeError:
            pass

    # Search (name/email)
    search = request.form.get("search")
    if search:
        search_term = f"%{search}%"
        query = query.filter(
            db.or_(
                Users.username.ilike(search_term),
                Users.email.ilike(search_term),
                Users.type.ilike(search_term),
                Users.user_id.ilike(search_term),
                Users.status.ilike(search_term),
                Company.name.ilike(search_term)
            )
        )

    # Sorting
    sortby = request.form.get("sort") or None
    order = request.form.get("order_by", "asc").lower() or None

    if sortby and hasattr(Users, sortby):
        sort_column = getattr(Users, sortby)
        if order == "desc":
            query = query.order_by(desc(sort_column))
        else:
            query = query.order_by(asc(sort_column))
    else:
        query = query.order_by(Users.user_id.asc())

    # Pagination
    pagination = query.paginate(page=current_page, per_page=per_page, error_out=False)
    users = pagination.items
    total_pages = pagination.pages
    total_results = pagination.total

    user_list = []
    for u in users:
        user_list.append({
            'user_id': u.user_id,
            'last_active':getattr(u, 'last_active', ""),
            'username': getattr(u, 'username', None),
            'email': u.email,
            'type': u.type,
            'status': getattr(u, 'status', None),
            'level': getattr(u, 'level', None),
            'date': u.date.isoformat() if u.date else None,
            'company_id': u.company_id,
            'company_name': u.company_name.name if u.company_name else None
        })

    return {
        "type": "success",
        "users": user_list,
        "pagination_data": {
            "current_page": current_page,
            "total_pages": total_pages,
            "total_results": total_results
        }
    }


@api_handles.route('/save_user', methods=['POST'])
@login_required
def save_user():
    if not is_admin(2):
        return jsonify({"type": "error", "message": "No permission to perform this action"})

    try:
        user_data = request.form.get("user_data")

        if not user_data:
            return {"type": "error", "message": "Missing user data"}

        data = json.loads(user_data)

        # Check required fields
        if not data.get("username") or not data.get("email") or not data.get("password"):
            return {"type": "error", "message": "Missing required fields"}

        if data.get("password") != data.get("repassword"):
            return {"type": "error", "message": "Passwords do not match"}
                       

        # Optional: check if email already exists
        existing_user = Users.query.filter_by(email=data.get("email")).first()
        if existing_user:
            return {"type": "error", "message": "Email already exists"}
        
        password = data.get("password")
        
        #Password validation: at least 8 chars, must contain both letters and numbers
        if len(password) < 8:
            return {"type": "error", "message": "Password must be at least 8 characters long"}

        if not (any(c.isalpha() for c in password) and any(c.isdigit() for c in password)):
            return {"type": "error", "message": "Password must contain both letters and numbers"}
        
        new_user = Users(
            username=data.get("username"),
            email=data.get("email"),
            type=data.get("type"),
            company_id=data.get("company_id"),
            password=generate_password_hash(data.get("password"), method="pbkdf2:sha256"),
            status="pending",
            avatar="user",
            date=func.now()
        )

        db.session.add(new_user)
        db.session.commit()

        return {"type": "success", "message": "User saved successfully!"}

    except Exception as e:
        return {"type": "error", "message": str(e)}



@api_handles.route('/remove_user', methods=['POST'])
@login_required
def remove_user():
    # --- Ensure only admins can perform this action ---
    if not is_admin(2):
        return jsonify({"type": "error", "message": "No permission to perform this action"})

    try:
        user_id = request.form.get("user_id")

        if not user_id:
            return {"type": "error", "message": "Missing user_id"}

        user = Users.query.get(int(user_id))
        if not user:
            return {"type": "error", "message": "User not found"}

        # --- Prevent deleting self ---
        if user.user_id == current_user.user_id:
            return {"type": "error", "message": "You cannot remove your own account"}

        # --- Prevent deleting admin accounts ---
        if user.type and user.type == 4:
            return {"type": "error", "message": "You cannot delete another admin account"}

        db.session.delete(user)
        db.session.commit()

        return {"type": "success", "message": f"User '{user.username}' removed successfully!"}

    except Exception as e:
        db.session.rollback()
        return {"type": "error", "message": str(e)}



@api_handles.route('/get_user_by_id', methods=['POST'])
@login_required
def get_user_by_id():

    try:
        user_id = request.form.get("user_id")

        if not user_id:
            return {"type": "error", "message": "Missing user_id"}

        user = Users.query.get(int(user_id))
        if not user:
            return {"type": "error", "message": "User not found"}

        user_data = {
            "user_id": user.user_id,
            "username": user.username,
            "email": user.email,
            "type": user.type,
            "status": user.status,
            "avatar": user.avatar,
            "company_id": user.company_id,
            # "department": user.department_id,
            # "college": user.college_id,
            "misc": user.misc,
            "date": user.date.strftime("%Y-%m-%d %H:%M:%S") if user.date else None
        }

        return {"type": "success", "user": user_data}

    except Exception as e:
        return {"type": "error", "message": str(e)}



@api_handles.route('/save_user_update', methods=['POST'])
@login_required
def save_user_update():
    if not is_admin(2):
        return jsonify({"type": "error", "message": "No permission to perform this action"})

    try:
        user_data = request.form.get("user_data")

        if not user_data:
            return {"type": "error", "message": "Missing user data"}

        data = json.loads(user_data)

        user_id = request.form.get("user_id")
        if not user_id:
            return {"type": "error", "message": "Missing user_id"}

        user = Users.query.get(int(user_id))
        if not user:
            return {"type": "error", "message": "User not found"}

        if user.user_id == current_user.user_id:
            return {"type": "error", "message": "You cannot modify your own account in here"}
            


        # Update fields
        if data.get("username"):
            user.username = data["username"]

        if data.get("type"):
            user.type = data["type"]
            
        if data.get("company_id"):
            user.company_id = data["company_id"]
            

        if data.get("email") and data["email"] != user.email:
            # If email changes, also set status to "pending"
            user.email = data["email"]
            user.status = "pending"

        db.session.commit()

        return {"type": "success", "message": "User updated successfully!"}

    except Exception as e:
        return {"type": "error", "message": str(e)}



@api_handles.route("/update_my_email", methods=["POST"])
@login_required
def update_my_email():
    new_email = request.form.get("email")

    if not new_email:
        return jsonify({"type": "error", "message": "Email is required."})

    # Only allow updates if user status is pending
    if current_user.status.lower() != "pending":
        return jsonify({
            "type": "error",
            "message": "Email updates are only allowed while your account status is 'pending'."
        })
    
    if current_user.email == new_email:
        return jsonify({
            "type": "error",
            "message": "The Email is the same as your current"
        })
    
    # Check if the new email is already used by another user
    existing_user = Users.query.filter_by(email=new_email).first()
    if existing_user:
        return jsonify({"type": "error", "message": "This email is already in use."})

    # Proceed with email update
    current_user.email = new_email
    db.session.commit()


    return jsonify({
        "type": "success",
        "message": f"Your email has been successfully updated to '{new_email}'."
    })


# ================================
# Users Section End
# ================================



# ================================
#  User Forms API start
# ================================

def parse_date_string(date_str):
    if not date_str:
        return None
    try:
        return datetime.strptime(date_str, "%Y-%m-%d")
    except (ValueError, TypeError):
        return None


# Purchase Request Section =====================================

#Saving data into the purchase request
@api_handles.route('/save_purchase_request', methods=['POST'])
@login_required
def save_purchase_request():
    try:
        purchase_data = request.form.get("purchase_data")
        if not purchase_data:
            return {"type": "error", "message": "Missing purchase_data"}
        
        data = json.loads(purchase_data)
        
        request_type  = "purchase_request"
        items         = data.get("items")
        status         = data.get("status", "pending")
        purpose       = data.get("purpose_of_request")
        approved_by   = data.get("approved_by")
        requested_by   = data.get("requested_by")
        date_required  = data.get("date_required")
        date_requested = data.get("date_requested", None)
        department_id = data.get("department_id")
        company_id     = data.get("company_id")
        
        
        misc_data = {
            "custom_logo": data.get("use_custom_logo", None)
        }
        
        
        if len(company_id) <= 0:
            company_id = current_user.company_id or None
        
        if not all([request_type, items, purpose]):
            return {"type": "error", "message": "Incomplete purchase request data"}

        # Compute total_amount from the 5th column (or at index 4) of each item
        try:
            items_list = json.loads(items) if isinstance(items, str) else items
        except (json.JSONDecodeError, TypeError):
            items_list = []

        total_amount = 0.0
        for row in items_list:
            try:
                total_amount += float(row[4])
            except (IndexError, ValueError, TypeError):
                pass

        new_purchase = PurchaseRequests(
            user_id            = current_user.user_id,
            type               = request_type,
            items              = items,
            purpose_of_request = purpose,
            approved_by        = approved_by,
            total_amount       = total_amount,
            requested_by       = requested_by,
            date_required      = date_required,
            department_id      = department_id,
            company_id         = company_id,
            status             = status,
            misc               = json.dumps(misc_data),
        )

        if date_requested:
            parsed_date = parse_date_string(date_requested)
            if parsed_date:
                new_purchase.date = parsed_date

        db.session.add(new_purchase)
        db.session.commit()             
        
        return {"type": "success", "message": "Purchase request saved successfully", "id": new_purchase.purchase_id}
    
    except Exception as e:
        db.session.rollback()
        return {"type": "error", "message": str(e)}




#Retriving Data of a purcahse request
@api_handles.route('/get_purchase_request_by_id', methods=['POST', 'GET'])
@login_required
def get_purchase_request_by_id():
    try:
        purchase_id = request.form.get("purchase_id") or request.args.get("purchase_id")
        
        includeCompany = request.form.get("include_company") or request.args.get("include_company")
        
        if not purchase_id:
            return {"type": "error", "message": "Missing purchase_id"}
            
        if not includeCompany or includeCompany == "0":
            includeCompany = False
        
        result = db.session.query(
            PurchaseRequests,
            Users.username.label("requestor_name"),
            Department.name.label("department_name"),
        ).outerjoin(
            Users, PurchaseRequests.user_id == Users.user_id
        ).outerjoin(
            Department, PurchaseRequests.department_id == Department.id
        ).filter(
            PurchaseRequests.purchase_id == int(purchase_id)
        ).first()

        if not result:
            return {"type": "error", "message": "Purchase request not found"}

        purchase, requestor_name, department_name = result

        latest_order = PurchaseOrder.query.filter(
            PurchaseOrder.purchase_id == purchase.purchase_id
        ).order_by(
            PurchaseOrder.order_id.desc()
        ).first()

        purchase_data = {
            "purchase_id":          purchase.purchase_id,
            "user_id":              purchase.user_id,
            "requestor_name":       requestor_name,
            "requested_by":         purchase.requested_by,
            "type":                 purchase.type,
            "items":                purchase.items,
            "purpose_of_request":   purchase.purpose_of_request,
            "misc":                 purchase.misc,
            "department_id":        purchase.department_id,
            "approved_by":          purchase.approved_by,
            "department_name":      department_name,
            "total_amount":         purchase.total_amount,
            "company_id":           purchase.company_id,
            "status":               purchase.status,
            "misc":                 purchase.misc,
            "date_required":        purchase.date_required,
            "date":                 purchase.date.strftime("%Y-%m-%d %H:%M:%S") if purchase.date else None,
            "purchase_order": {
                "hasOrder": latest_order is not None,
                "order_id": latest_order.order_id if latest_order else None,
                "po_no":    latest_order.po_no if latest_order else None,
            },
        }
        

        if includeCompany:
            company_data = Company.query.get(purchase.company_id)
            
            if company_data:
                com_data = {
                    "name":company_data.name,
                    "logo_link": company_data.logo_link,
                    "address": company_data.address
                }
                
                purchase_data["company_data"] = com_data
        
        
        return {"type": "success", "purchase": purchase_data}
    except Exception as e:
        return {"type": "error", "message": str(e)}
        
        


#Updating data in the purchase request
@api_handles.route('/update_purchase_request', methods=['POST'])
@login_required
def update_purchase_request():
    try:
        purchase_data = request.form.get("purchase_data")
        purchase_id = request.form.get("purchase_id")
        
        if not purchase_data:
            return {"type": "error", "message": "Missing purchase_data"}
        
        data = json.loads(purchase_data)
      
        items         = data.get("items")
        purpose       = data.get("purpose_of_request")
        date_required = data.get("date_required")
        requested_by  = data.get("requested_by", None)
        approved_by   = data.get("approved_by")
        department_id = data.get("department_id")
        date_requested = data.get("date_requested", None)
        company_id = data.get("company_id")
        
        misc_data = {
            "custom_logo": data.get("use_custom_logo", None)
        }
        
        
        if len(company_id) <= 0:
            company_id = current_user.company_id or None

        if not purchase_id:
            return {"type": "error", "message": "Missing purchase_id"}

        if not all([items, purpose]):
            return {"type": "error", "message": "Incomplete purchase request data"}

        purchase = PurchaseRequests.query.get(purchase_id)
        if not purchase:
            return {"type": "error", "message": "Purchase request not found"}

        # Compute total_amount from the 5th column (or at index 4) of each item
        try:
            items_list = json.loads(items) if isinstance(items, str) else items
        except (json.JSONDecodeError, TypeError):
            items_list = []

        total_amount = 0.0
        for row in items_list:
            try:
                total_amount += float(row[4])
            except (IndexError, ValueError, TypeError):
                pass

        purchase.items              = items
        purchase.purpose_of_request = purpose
        purchase.total_amount       = total_amount
        purchase.approved_by        = approved_by
        purchase.date_required      = date_required
        purchase.requested_by       = requested_by
        purchase.department_id      = department_id
        purchase.company_id         = company_id
        purchase.misc = json.dumps(misc_data)
        
        
        if date_requested:
            parsed_date = parse_date_string(date_requested)
            if parsed_date:
                purchase.date = parsed_date
        


        db.session.commit()
        return {"type": "success", "message": "Purchase request updated successfully"}
    
    except Exception as e:
        db.session.rollback()
        return {"type": "error", "message": str(e)}



@api_handles.route('/update_purchase_order', methods=['POST'])
@login_required
def update_purchase_order():
    try:
        order_data = request.form.get("order_data")
        order_id   = request.form.get("purchase_order_id")

        if not order_data:
            return {"type": "error", "message": "Missing order_data"}

        if not order_id:
            return {"type": "error", "message": "Missing purchase_order_id"}

        data = json.loads(order_data)

        po_no                   = (data.get("po_no") or "").strip()
        supplier_name           = data.get("supplier_name")
        supplier_address        = data.get("supplier_address")
        contact_person          = data.get("contact_person")
        supplier_contact_number = data.get("supplier_contact_number")
        payment_terms           = data.get("payment_terms")
        remarks                 = data.get("remarks")
        prepared_by             = data.get("prepared_by")
        approved_by             = data.get("approved_by")

        if not all([po_no, supplier_name]):
            return {"type": "error", "message": "Incomplete purchase order data"}

        order = db.session.get(PurchaseOrder, int(order_id))
        if not order:
            return {"type": "error", "message": "Purchase order not found"}

        duplicate = PurchaseOrder.query.filter(
            PurchaseOrder.po_no == po_no,
            PurchaseOrder.order_id != order.order_id
        ).first()
        if duplicate:
            return {"type": "error", "message": f"PO No. {po_no} already exists"}

        order.po_no                   = po_no
        order.supplier_name           = supplier_name
        order.supplier_address        = supplier_address
        order.contact_person          = contact_person
        order.supplier_contact_number = supplier_contact_number
        order.payment_terms           = payment_terms
        order.remarks                 = remarks
        order.prepared_by             = prepared_by
        order.approved_by             = approved_by
        order.json_data               = order_data

        db.session.commit()
        return {"type": "success", "message": "Purchase order updated successfully", "id": order.order_id}

    except Exception as e:
        db.session.rollback()
        return {"type": "error", "message": str(e)}


#Removing a purchase request
@api_handles.route('/remove_purchase_request_file', methods=['POST'])
@login_required
def remove_purchase_request_file():
    try:
        purchase_id = request.form.get("purchase_id")
        if not purchase_id:
            return {"type": "error", "message": "Missing purchase_id"}

        purchase = PurchaseRequests.query.get(purchase_id)
        if not purchase:
            return {"type": "error", "message": "Purchase request not found"}

        if not is_admin() and purchase.user_id != current_user.user_id:
            return jsonify({"type": "error", "message": "No permission to perform this action"})

        if purchase.status == "approved" or purchase.status == "processed":
            return {"type": "error", "message": "Cannot remove an approved or processed purchase request"}

        db.session.delete(purchase)
        db.session.commit()
        return {"type": "success", "message": "Purchase request removed successfully"}

    except Exception as e:
        db.session.rollback()
        return {"type": "error", "message": str(e)}


@api_handles.route('/purchase_request_list', methods=['POST', 'GET'])
@login_required
def purchase_request_list():
    try:
        current_page = int(request.form.get("page") or 1)
    except ValueError:
        current_page = 1

    per_page = post_per_page

    latest_order = db.session.query(
        PurchaseOrder.purchase_id.label("purchase_id"),
        db.func.max(PurchaseOrder.order_id).label("order_id"),
    ).group_by(PurchaseOrder.purchase_id).subquery()

    query = db.session.query(
        PurchaseRequests,
        Users.username.label("requestor_name"),
        Department.name.label("department_name"),
        PurchaseOrder.order_id.label("order_id"),
        PurchaseOrder.po_no.label("po_no"),
    ).outerjoin(
        Users, PurchaseRequests.user_id == Users.user_id
    ).outerjoin(
        Department, PurchaseRequests.department_id == Department.id
    ).outerjoin(
        latest_order, latest_order.c.purchase_id == PurchaseRequests.purchase_id
    ).outerjoin(
        PurchaseOrder, PurchaseOrder.order_id == latest_order.c.order_id
    )

    # Filters
    filters_raw = request.form.get("filters")
    if filters_raw:
        try:
            filters = json.loads(filters_raw)

            if 'type' in filters and filters['type']:
                query = query.filter(PurchaseRequests.type == filters['type'])

            if 'status' in filters and filters['status']:
                query = query.filter(PurchaseRequests.status == filters['status'])

            if 'department_id' in filters and filters['department_id']:
                query = query.filter(PurchaseRequests.department_id == int(filters['department_id']))

            if 'user_id' in filters and filters['user_id']:
                query = query.filter(PurchaseRequests.user_id == int(filters['user_id']))

        except json.JSONDecodeError:
            pass
    
    
    # User Filters
    if is_admin(3):
        query = query.filter(PurchaseRequests.user_id == current_user.user_id)
    
    # Search
    search = request.form.get("search")
    if search:
        search_term = f"%{search}%"
        query = query.filter(
            db.or_(
                PurchaseRequests.type.ilike(search_term),
                PurchaseRequests.purpose_of_request.ilike(search_term),
                PurchaseRequests.misc.ilike(search_term),
                PurchaseRequests.items.ilike(search_term),
                PurchaseRequests.status.ilike(search_term),
                PurchaseRequests.requested_by.ilike(search_term),
                Users.username.ilike(search_term),
                Department.name.ilike(search_term),
            )
        )

    # Sorting
    sortby = request.form.get("sort")
    order = request.form.get("order_by", "asc").lower()

    sortable_columns = {
        "purchase_id": PurchaseRequests.purchase_id,
        "type": PurchaseRequests.type,
        "total_amount": PurchaseRequests.total_amount,
        "status": PurchaseRequests.status,
        "date": PurchaseRequests.date,
        "date_required": PurchaseRequests.date_required,
        "department_id": PurchaseRequests.department_id,
        "user_id": PurchaseRequests.user_id,
        "requestor_name": Users.username,
        "department_name": Department.name,
    }

    if sortby in sortable_columns:
        sort_column = sortable_columns[sortby]
        if order == "desc":
            query = query.order_by(desc(sort_column))
        else:
            query = query.order_by(asc(sort_column))
    else:
        query = query.order_by(PurchaseRequests.purchase_id.desc())

    # Pagination
    pagination = query.paginate(page=current_page, per_page=per_page, error_out=False)

    results = pagination.items
    total_pages = pagination.pages
    total_results = pagination.total

    purchase_req_list = []

    for record, requestor_name, department_name, order_id, po_no in results:
        try:
            items = json.loads(record.items) if record.items else []
        except (json.JSONDecodeError, TypeError):
            items = []

        purchase_req_list.append({
            "purchase_id": record.purchase_id,
            "user_id": record.user_id,
            "requestor_name": requestor_name,
            "department_id": record.department_id,
            "department_name": department_name,
            "type": record.type,
            "items": items,
            "purpose_of_request": record.purpose_of_request,
            "total_amount": record.total_amount,
            "misc": record.misc,
            "status": record.status,
            "date_required": record.date_required,
            "date": record.date.strftime("%Y-%m-%d %H:%M:%S") if record.date else None,
            "purchase_order": {
                "hasOrder": order_id is not None,
                "order_id": order_id,
                "po_no": po_no,
            },
        })

    return {
        "type": "success",
        "purchase_req_list": purchase_req_list,
        "pagination_data": {
            "current_page": current_page,
            "total_pages": total_pages,
            "total_results": total_results
        }
    }



@api_handles.route('/updatePurchaseReqStatus', methods=['POST'])
@login_required
def updatePurchaseReqStatus():
    
    accepted_status = ["approved", "pending", "processed"]
    
    try:
        if not is_admin():
            return jsonify({'type': 'error', 'message': 'Unauthorized'})

        request_id = request.form.get("purchase_id")
        status = request.form.get("status")

        if not all([request_id, status]):
            return jsonify({'type': 'error', 'message': 'Missing a required field'})
        
        if not status in accepted_status:
            return jsonify({'type': 'error', 'message': 'Invalid Value for Status: '+ status})
        
        record = PurchaseRequests.query.get(request_id)
        if not record:
            return jsonify({'type': 'error', 'message': 'Record not found'})

        record.status = status

        if status == "approved":
            record.date_approved = manila_time().strftime('%Y-%m-%d %H:%M:%S')
        elif status == "processed":
            record.date_completed = manila_time().strftime('%Y-%m-%d %H:%M:%S')
        elif status == "pending":
            record.date_approved = None
            record.date_completed = None

        db.session.commit()

        return jsonify({'type': 'success', 'message': 'Status updated successfully'})

    except Exception as e:
        db.session.rollback()
        return jsonify({'type': 'error', 'message': str(e)})
        
    
# ================================
# Purchase Request End ===========
# ================================        
    
    
    
# ================================
# Purchase Order Start ===========
# ================================        

@api_handles.route('/get_lastest_order_id', methods=['GET','POST'])
@login_required
def get_lastest_order_id():
    try:
        candidate = db.session.query(func.max(PurchaseOrder.order_id)).scalar() or 0

        for attempt in range(10000):
            taken = PurchaseOrder.query.filter(
                PurchaseOrder.po_no.in_([str(candidate), str(candidate).zfill(5)])
            ).first()

            if not taken:
                break

        return {"type": "success", "message": "Last inserted id", "id": candidate}

    except Exception as e:
        return {"type": "error", "message": str(e)}
        

@api_handles.route('/get_lastest_standalone_order_id', methods=['GET','POST'])
@login_required
def get_lastest_standalone_order_id():
    try:
        candidate = db.session.query(func.max(PurchaseOrder.order_id)).scalar() or 0

        for attempt in range(10000):
            taken = PurchaseOrder.query.filter(
                PurchaseOrder.po_no.in_([str(candidate), str(candidate).zfill(5)])
            ).first()

            if not taken:
                break


        return {"type": "success", "message": "order count", "count": candidate}

    except Exception as e:
        return {"type": "error", "message": str(e)}
        
        

@api_handles.route('/get_order_by_id', methods=['GET','POST'])
@login_required
def get_order_by_id():
    try:
        order_id = request.form.get("purchase_order_id") or request.args.get("purchase_order_id")
        includeCompany = request.form.get("include_company") or request.args.get("include_company")

        if not order_id:
            return {"type": "error", "message": "Missing purchase_order_id"}

        if not includeCompany or includeCompany == "0":
            includeCompany = False

        result = db.session.query(
            PurchaseOrder,
            PurchaseRequests,
            Users.username.label("requestor_name"),
            Department.name.label("department_name"),
        ).outerjoin(
            PurchaseRequests, PurchaseOrder.purchase_id == PurchaseRequests.purchase_id
        ).outerjoin(
            Users, PurchaseRequests.user_id == Users.user_id
        ).outerjoin(
            Department, PurchaseRequests.department_id == Department.id
        ).filter(
            PurchaseOrder.order_id == int(order_id)
        ).first()

        if not result:
            return {"type": "error", "message": "Purchase order not found"}

        order, purchase, requestor_name, department_name = result

        order_data = {
            "order_id":                order.order_id,
            "purchase_id":             order.purchase_id,
            "user_id":                 order.user_id,
            "po_no":                   order.po_no,
            "type":                    order.type,
            "supplier_name":           order.supplier_name,
            "supplier_address":        order.supplier_address,
            "contact_person":          order.contact_person,
            "supplier_contact_number": order.supplier_contact_number,
            "payment_terms":           order.payment_terms,
            "remarks":                 order.remarks,
            "prepared_by":             order.prepared_by,
            "approved_by":             order.approved_by,
            "misc":                    order.misc,
            "json_data":               order.json_data,
            "date":                    order.date.strftime("%Y-%m-%d %H:%M:%S") if order.date else None,
        }

        purchase_data = None
        if purchase:
            purchase_data = {
                "purchase_id":        purchase.purchase_id,
                "user_id":            purchase.user_id,
                "requestor_name":     requestor_name,
                "requested_by":       purchase.requested_by,
                "type":               purchase.type,
                "items":              purchase.items,
                "purpose_of_request": purchase.purpose_of_request,
                "department_id":      purchase.department_id,
                "department_name":    department_name,
                "approved_by":        purchase.approved_by,
                "total_amount":       purchase.total_amount,
                "company_id":         purchase.company_id,
                "status":             purchase.status,
                "misc":               purchase.misc,
                "date_required":      purchase.date_required,
                "date":               purchase.date.strftime("%Y-%m-%d %H:%M:%S") if purchase.date else None,
            }

            if includeCompany:
                company_data = Company.query.get(purchase.company_id)

                if company_data:
                    purchase_data["company_data"] = {
                        "name":      company_data.name,
                        "logo_link": company_data.logo_link,
                        "address":   company_data.address,
                    }

        return {"type": "success", "order": order_data, "purchase": purchase_data}

    except Exception as e:
        return {"type": "error", "message": str(e)}


#get an item from only the standalone types
@api_handles.route('/get_order_by_id_standalone', methods=['GET','POST'])
@login_required
def get_order_by_id_standalone():
    try:
        order_id = request.form.get("order_id") or request.args.get("order_id")
        includeCompany = request.form.get("include_company") or request.args.get("include_company")

        if not order_id:
            return {"type": "error", "message": "Missing order_id"}

        if not includeCompany or includeCompany == "0":
            includeCompany = False

        result = db.session.query(
            PurchaseOrder,
            Department.name.label("department_name"),
        ).outerjoin(
            Department, PurchaseOrder.department_id == Department.id
        ).filter(
            PurchaseOrder.order_id == int(order_id),
            PurchaseOrder.type == "standalone"
        ).first()

        if not result:
            return {"type": "error", "message": "Standalone purchase order not found"}

        order, department_name = result

        order_data = {
            "order_id":                order.order_id,
            "purchase_id":             order.purchase_id,
            "user_id":                 order.user_id,
            "po_no":                   order.po_no,
            "type":                    order.type,
            "supplier_name":           order.supplier_name,
            "supplier_address":        order.supplier_address,
            "contact_person":          order.contact_person,
            "supplier_contact_number": order.supplier_contact_number,
            "payment_terms":           order.payment_terms,
            "remarks":                 order.remarks,
            "prepared_by":             order.prepared_by,
            "approved_by":             order.approved_by,
            "items":                   order.items,
            "department_id":           order.department_id,
            "department_name":         department_name,
            "company_id":              order.company_id,
            "total_amount":            order.total_amount,
            "status":                  order.status,
            "misc":                    order.misc,
            "json_data":               order.json_data,
            "date":                    order.date.strftime("%Y-%m-%d %H:%M:%S") if order.date else None,
        }

        if includeCompany and order.company_id:
            company_data = Company.query.get(order.company_id)

            if company_data:
                order_data["company_data"] = {
                    "name":      company_data.name,
                    "logo_link": company_data.logo_link,
                    "address":   company_data.address,
                }

        return {"type": "success", "order": order_data, "purchase": None}

    except Exception as e:
        return {"type": "error", "message": str(e)}


@api_handles.route('/save_purchase_order', methods=['POST'])
@login_required
def save_purchase_order():
    try:
        order_data = request.form.get("order_data")
        if not order_data:
            return {"type": "error", "message": "Missing order_data"}

        data = json.loads(order_data)

        order_type              = "purchase_order"
        purchase_id             = data.get("purchase_id")
        po_no                   = data.get("po_no")
        supplier_name           = data.get("supplier_name")
        supplier_address        = data.get("supplier_address")
        contact_person          = data.get("contact_person")
        supplier_contact_number = data.get("supplier_contact_number")
        payment_terms           = data.get("payment_terms")
        remarks                 = data.get("remarks")
        prepared_by             = data.get("prepared_by")
        approved_by             = data.get("approved_by")
        date_ordered            = data.get("date", None)

        misc_data = {
            "custom_logo": data.get("use_custom_logo", None)
        }
        
        po_no = po_no.strip()

        existing_order = PurchaseOrder.query.filter_by(po_no=po_no).first()
        if existing_order:
            return {"type": "error", "message": f"PO No. {po_no} already exists"}
        
        if not all([order_type, purchase_id, po_no, supplier_name, approved_by]):
            return {"type": "error", "message": "Incomplete purchase order data"}

        purchase = PurchaseRequests.query.get(purchase_id)
        if not purchase:
            return {"type": "error", "message": "Linked purchase request not found"}

        new_order = PurchaseOrder(
            user_id                 = current_user.user_id,
            purchase_id             = purchase_id,
            po_no                   = po_no,
            type                    = order_type,
            supplier_name           = supplier_name,
            supplier_address        = supplier_address,
            contact_person          = contact_person,
            supplier_contact_number = supplier_contact_number,
            payment_terms           = payment_terms,
            remarks                 = remarks,
            prepared_by             = prepared_by,
            approved_by             = approved_by,
            misc                    = json.dumps(misc_data),
            json_data               = order_data,
        )

        if date_ordered:
            parsed_date = parse_date_string(date_ordered)
            if parsed_date:
                new_order.date = parsed_date

        db.session.add(new_order)
        db.session.commit()

        return {"type": "success", "message": "Purchase order saved successfully", "id": new_order.order_id}

    except Exception as e:
        db.session.rollback()
        return {"type": "error", "message": str(e)}


#APIs for Standalone Purchase Orders

@api_handles.route('/save_purchase_order_standalone', methods=['POST'])
@login_required
def save_purchase_order_standalone():
    try:
        order_data = request.form.get("order_data")
        if not order_data:
            return {"type": "error", "message": "Missing order_data"}

        data = json.loads(order_data)

        order_type              = "standalone"
        purchase_id             = data.get("purchase_id")
        po_no                   = data.get("po_no")
        supplier_name           = data.get("supplier_name")
        supplier_address        = data.get("supplier_address")
        contact_person          = data.get("contact_person")
        supplier_contact_number = data.get("supplier_contact_number")
        payment_terms           = data.get("payment_terms")
        remarks                 = data.get("remarks")
        items                   = data.get("items")
        prepared_by             = data.get("prepared_by")
        approved_by             = data.get("approved_by")
        date_ordered            = data.get("date", None)
        status                  = data.get("status", 'pending')
        
        department_id  = data.get("department_id")
        company_id     = data.get("company_id")

        misc_data = {
            "custom_logo": data.get("use_custom_logo", None)
        }
        
                
        if len(company_id) <= 0:
            company_id = current_user.company_id or None
        
        po_no = po_no.strip()

        existing_order = PurchaseOrder.query.filter_by(po_no=po_no).first()
        if existing_order:
            return {"type": "error", "message": f"PO No. {po_no} already exists"}
        
        if not all([order_type, po_no, supplier_name, approved_by]):
            return {"type": "error", "message": "Incomplete purchase order data"}
        
        
        # Compute total_amount from the 5th column (or at index 4) of each item
        try:
            items_list = json.loads(items) if isinstance(items, str) else items
        except (json.JSONDecodeError, TypeError):
            items_list = []

        total_amount = 0.0
        for row in items_list:
            try:
                total_amount += float(row[4])
            except (IndexError, ValueError, TypeError):
                pass

        new_order = PurchaseOrder(
            user_id                 = current_user.user_id,

            po_no                   = po_no,
            type                    = order_type,
            supplier_name           = supplier_name,
            supplier_address        = supplier_address,
            contact_person          = contact_person,
            supplier_contact_number = supplier_contact_number,
            payment_terms           = payment_terms,
            remarks                 = remarks,
            prepared_by             = prepared_by,
            approved_by             = approved_by,
            items                   = items,
            misc                    = json.dumps(misc_data),
            json_data               = order_data,
            
            total_amount = total_amount,
            department_id = department_id,
            company_id = company_id
        )

        if date_ordered:
            parsed_date = parse_date_string(date_ordered)
            if parsed_date:
                new_order.date = parsed_date

        db.session.add(new_order)
        db.session.commit()

        return {"type": "success", "message": "Purchase order saved successfully", "id": new_order.order_id}

    except Exception as e:
        db.session.rollback()
        return {"type": "error", "message": str(e)}


@api_handles.route('/purchase_order_list', methods=['POST', 'GET'])
@login_required
def purchase_order_list():
    try:
        current_page = int(request.form.get("page") or 1)
    except ValueError:
        current_page = 1

    per_page = post_per_page

    query = db.session.query(
        PurchaseOrder,
        Users.username.label("creator_name"),
        Department.name.label("department_name"),
    ).outerjoin(
        Users, PurchaseOrder.user_id == Users.user_id
    ).outerjoin(
        Department, PurchaseOrder.department_id == Department.id
    ).filter(
        PurchaseOrder.type == "standalone"
    )

    filters_raw = request.form.get("filters")
    if filters_raw:
        try:
            filters = json.loads(filters_raw)

            if 'status' in filters and filters['status']:
                query = query.filter(PurchaseOrder.status == filters['status'])

            if 'department_id' in filters and filters['department_id']:
                query = query.filter(PurchaseOrder.department_id == int(filters['department_id']))

            if 'user_id' in filters and filters['user_id']:
                query = query.filter(PurchaseOrder.user_id == int(filters['user_id']))

        except (json.JSONDecodeError, ValueError, TypeError):
            pass

    if not is_admin():
        query = query.filter(PurchaseOrder.user_id == current_user.user_id)

    search = request.form.get("search")
    if search:
        search_term = f"%{search}%"
        query = query.filter(
            db.or_(
                PurchaseOrder.po_no.ilike(search_term),
                PurchaseOrder.supplier_name.ilike(search_term),
                PurchaseOrder.supplier_address.ilike(search_term),
                PurchaseOrder.contact_person.ilike(search_term),
                PurchaseOrder.supplier_contact_number.ilike(search_term),
                PurchaseOrder.remarks.ilike(search_term),
                PurchaseOrder.prepared_by.ilike(search_term),
                PurchaseOrder.approved_by.ilike(search_term),
                PurchaseOrder.items.ilike(search_term),
                PurchaseOrder.status.ilike(search_term),
                Users.username.ilike(search_term),
                Department.name.ilike(search_term),
            )
        )

    sortby = request.form.get("sort")
    order = request.form.get("order_by", "asc").lower()

    sortable_columns = {
        "order_id": PurchaseOrder.order_id,
        "po_no": PurchaseOrder.po_no,
        "supplier_name": PurchaseOrder.supplier_name,
        "total_amount": PurchaseOrder.total_amount,
        "status": PurchaseOrder.status,
        "date": PurchaseOrder.date,
        "department_id": PurchaseOrder.department_id,
        "user_id": PurchaseOrder.user_id,
        "creator_name": Users.username,
        "department_name": Department.name,
    }

    if sortby in sortable_columns:
        sort_column = sortable_columns[sortby]
        if order == "desc":
            query = query.order_by(desc(sort_column))
        else:
            query = query.order_by(asc(sort_column))
    else:
        query = query.order_by(PurchaseOrder.order_id.desc())

    pagination = query.paginate(page=current_page, per_page=per_page, error_out=False)

    results = pagination.items
    total_pages = pagination.pages
    total_results = pagination.total

    purchase_order_list = []

    for record, creator_name, department_name in results:
        try:
            items = json.loads(record.items) if record.items else []
        except (json.JSONDecodeError, TypeError):
            items = []

        purchase_order_list.append({
            "order_id": record.order_id,
            "po_no": record.po_no,
            "type": record.type,
            "user_id": record.user_id,
            "creator_name": creator_name,
            "department_id": record.department_id,
            "department_name": department_name,
            "company_id": record.company_id,
            "supplier_name": record.supplier_name,
            "supplier_address": record.supplier_address,
            "contact_person": record.contact_person,
            "supplier_contact_number": record.supplier_contact_number,
            "payment_terms": record.payment_terms,
            "remarks": record.remarks,
            "prepared_by": record.prepared_by,
            "approved_by": record.approved_by,
            "items": items,
            "total_amount": record.total_amount,
            "status": record.status,
            "misc": record.misc,
            "date": record.date.strftime("%Y-%m-%d %H:%M:%S") if record.date else None,
        })

    return {
        "type": "success",
        "purchase_order_list": purchase_order_list,
        "pagination_data": {
            "current_page": current_page,
            "total_pages": total_pages,
            "total_results": total_results
        }
    }


@api_handles.route('/update_purchase_order_standalone', methods=['POST'])
@login_required
def update_purchase_order_standalone():
    try:
        order_data = request.form.get("order_data")
        order_id   = request.form.get("order_id")

        if not order_data:
            return {"type": "error", "message": "Missing order_data"}

        if not order_id:
            return {"type": "error", "message": "Missing order_id"}

        data = json.loads(order_data)

        po_no                   = (data.get("po_no") or "").strip()
        supplier_name           = data.get("supplier_name")
        supplier_address        = data.get("supplier_address")
        contact_person          = data.get("contact_person")
        supplier_contact_number = data.get("supplier_contact_number")
        payment_terms           = data.get("payment_terms")
        remarks                 = data.get("remarks")
        prepared_by             = data.get("prepared_by")
        approved_by             = data.get("approved_by")
        items                   = data.get("items")
        department_id           = data.get("department_id")
        company_id              = data.get("company_id")
        status                  = data.get("status")
        date_ordered            = data.get("date", None)

        if not company_id:
            company_id = current_user.company_id or None

        if not all([po_no, supplier_name, approved_by, items]):
            return {"type": "error", "message": "Incomplete purchase order data"}

        order = PurchaseOrder.query.filter(
            PurchaseOrder.order_id == int(order_id),
            PurchaseOrder.type == "standalone"
        ).first()
        if not order:
            return {"type": "error", "message": "Standalone purchase order not found"}

        duplicate = PurchaseOrder.query.filter(
            PurchaseOrder.po_no == po_no,
            PurchaseOrder.order_id != order.order_id
        ).first()
        if duplicate:
            return {"type": "error", "message": f"PO No. {po_no} already exists"}

        try:
            items_list = json.loads(items) if isinstance(items, str) else items
        except (json.JSONDecodeError, TypeError):
            items_list = []

        total_amount = 0.0
        for row in items_list:
            try:
                total_amount += float(row[4])
            except (IndexError, ValueError, TypeError):
                pass
        
        
        
        order.po_no                   = po_no
        order.supplier_name           = supplier_name
        order.supplier_address        = supplier_address
        order.contact_person          = contact_person
        order.supplier_contact_number = supplier_contact_number
        order.payment_terms           = payment_terms
        order.remarks                 = remarks
        order.prepared_by             = prepared_by
        order.approved_by             = approved_by
        order.items                   = items if isinstance(items, str) else json.dumps(items)
        order.department_id           = department_id
        order.company_id              = company_id
        order.total_amount            = total_amount
        order.json_data               = order_data

        if status:
            order.status = status

        if "use_custom_logo" in data:
            order.misc = json.dumps({"custom_logo": data.get("use_custom_logo")})

        if date_ordered:
            parsed_date = parse_date_string(date_ordered)
            if parsed_date:
                order.date = parsed_date

        db.session.commit()
        return {"type": "success", "message": "Standalone purchase order updated successfully", "id": order.order_id}

    except Exception as e:
        db.session.rollback()
        return {"type": "error", "message": str(e)}


#For updating purchase request status
@api_handles.route('/updatePurchaseOrderStatus', methods=['POST'])
@login_required
def updatePurchaseOrderStatus_():

    accepted_status = ["approved", "pending", "processed"]

    try:
        if not is_admin():
            return jsonify({'type': 'error', 'message': 'Unauthorized'})

        order_id = request.form.get("order_id")
        status = request.form.get("status")

        if not all([order_id, status]):
            return jsonify({'type': 'error', 'message': 'Missing a required field'})

        if status not in accepted_status:
            return jsonify({'type': 'error', 'message': 'Invalid Value for Status: ' + status})

        record = PurchaseOrder.query.filter(
            PurchaseOrder.order_id == int(order_id),
            PurchaseOrder.type == "standalone"
        ).first()
        if not record:
            return jsonify({'type': 'error', 'message': 'Record not found'})

        record.status = status

        db.session.commit()

        return jsonify({'type': 'success', 'message': 'Status updated successfully'})

    except Exception as e:
        db.session.rollback()
        return jsonify({'type': 'error', 'message': str(e)})
        

        
#Removing a standalone purchase a pending order
@api_handles.route('/remove_purchase_order_standalone', methods=['POST'])
@login_required
def remove_purchase_order_standalone():
    try:
        order_id = request.form.get("order_id")
        if not order_id:
            return {"type": "error", "message": "Missing order_id"}

        order = PurchaseOrder.query.filter(
            PurchaseOrder.order_id == int(order_id),
            PurchaseOrder.type == "standalone"
        ).first()
        if not order:
            return {"type": "error", "message": "Standalone purchase order not found"}

        if not is_admin() and order.user_id != current_user.user_id:
            return {"type": "error", "message": "No permission to perform this action"}

        if order.status == "approved" or order.status == "processed":
            return {"type": "error", "message": "Cannot remove an approved or processed purchase order"}

        db.session.delete(order)
        db.session.commit()
        return {"type": "success", "message": "Purchase order removed successfully"}

    except Exception as e:
        db.session.rollback()
        return {"type": "error", "message": str(e)}  

# ================================
# Purchase Order End   ===========
# ================================



# ================================
# User Forms API End
# ================================



# ================================
# Dashboard APIs Start
# ===========================-----
@api_handles.route('/get_fuel_requisition_stats', methods=['POST', 'GET'])
@login_required
def get_fuel_requisition_stats():
    try:
        data = json.loads(request.form.get('form_data', '{}'))
        year_range = request.form.get("year_ranges") or "2000-01, 2027-01"
        year_range = [y.strip() for y in year_range.split(",")]
        
        query = db.session.query(
            FuelRequisitionRecords.destination,
            FuelRequisitionRecords.json_data,
            FuelRequisitionRecords.no_of_ltrs,
            FuelRequisitionRecords.so_theoactl_end_l,
            FuelRequisitionRecords.status,
            FuelRequisitionRecords.type,
            FuelRequisitionRecords.date,
            FuelRequisitionRecords.activity_type,
            Vehicles.plate_no,
            DriverCrew.name.label('driver_name'),
        ).join(Vehicles, FuelRequisitionRecords.vehicle_id == Vehicles.id, isouter=True) \
         .join(DriverCrew, FuelRequisitionRecords.requested_by == DriverCrew.id, isouter=True)

        if year_range and len(year_range) == 2:
            start_year, start_month = map(int, year_range[0].split("-"))
            end_year, end_month = map(int, year_range[1].split("-"))

            start_date = datetime(start_year, start_month, 1)
            last_day = calendar.monthrange(end_year, end_month)[1]  
            end_date = datetime(end_year, end_month, last_day, 23, 59, 59)

            query = query.filter(
                FuelRequisitionRecords.date >= start_date,
                FuelRequisitionRecords.date <= end_date
            )

        records = query.all()

        # -- helpers ----------------------------------------------
        def to_float(val):
            try:
                v = str(val).strip()
                if v.startswith('(') and v.endswith(')'):
                    return float(v[1:-1])
                return float(v)
            except:
                return 0.0

        def is_shortage(val):
            try:
                v = str(val).strip()
                if v.startswith('(') and v.endswith(')'):
                    return True
                return float(v) <= 0
            except:
                return False

        # -- KPI --------------------------------------------------
        total_records = len(records)
        total_liters = sum(to_float(r.no_of_ltrs) for r in records)

        liters_by_status = {}
        count_by_status = {}
        for r in records:
            s = r.status or 'Unknown'
            liters_by_status[s] = liters_by_status.get(s, 0.0) + to_float(r.no_of_ltrs)
            count_by_status[s] = count_by_status.get(s, 0) + 1

        count_by_type = {}
        for r in records:
            t = r.type or 'Unknown'
            count_by_type[t] = count_by_type.get(t, 0) + 1

        # -- Vehicle-based ----------------------------------------─
        vehicle_liters = {}
        vehicle_count = {}
        for r in records:
            vname = r.plate_no or 'Unknown'
            vehicle_liters[vname] = vehicle_liters.get(vname, 0.0) + to_float(r.no_of_ltrs)
            vehicle_count[vname] = vehicle_count.get(vname, 0) + 1

        top_vehicles_by_liters = sorted(vehicle_liters.items(), key=lambda x: x[1], reverse=True)[:10]
        top_vehicles_by_count = sorted(vehicle_count.items(), key=lambda x: x[1], reverse=True)[:10]
        avg_liters_per_vehicle = {k: round(vehicle_liters[k] / vehicle_count[k], 2) for k in vehicle_liters}

        # -- Driver-based ------------------------------------------
        driver_liters = {}
        driver_count = {}
        for r in records:
            dname = r.driver_name or 'Unknown'
            driver_liters[dname] = driver_liters.get(dname, 0.0) + to_float(r.no_of_ltrs)
            driver_count[dname] = driver_count.get(dname, 0) + 1

        top_drivers_by_count = sorted(driver_count.items(), key=lambda x: x[1], reverse=True)[:10]
        top_drivers_by_liters = sorted(driver_liters.items(), key=lambda x: x[1], reverse=True)[:10]

        # -- Time-based --------------------------------------------
        count_by_month = {}
        liters_by_month = {}
        count_by_day = {}
        for r in records:
            if r.date:
                month_key = r.date.strftime('%Y-%m')
                day_key = r.date.strftime('%Y-%m-%d')
                count_by_month[month_key] = count_by_month.get(month_key, 0) + 1
                liters_by_month[month_key] = liters_by_month.get(month_key, 0.0) + to_float(r.no_of_ltrs)
                count_by_day[day_key] = count_by_day.get(day_key, 0) + 1

        # -- Shortage / Over --------------------------------------─
        shortage_count = 0
        over_count = 0
        shortage_by_vehicle = {}
        shortage_by_driver = {}
        for r in records:
            vname = r.plate_no or 'Unknown'
            dname = r.driver_name or 'Unknown'
            if r.so_theoactl_end_l and str(r.so_theoactl_end_l).strip() not in ('', 'None'):
                if is_shortage(r.so_theoactl_end_l):
                    shortage_count += 1
                    shortage_by_vehicle[vname] = shortage_by_vehicle.get(vname, 0) + 1
                    shortage_by_driver[dname] = shortage_by_driver.get(dname, 0) + 1
                else:
                    over_count += 1

        # -- Destination / Activity --------------------------------
        top_destinations = {}
        for r in records:
            try:
                dest_list = json.loads(r.destination or '[]')
                for item in dest_list:
                    dest = item[0] if isinstance(item, list) and item else str(item)
                    top_destinations[dest] = top_destinations.get(dest, 0) + 1
            except:
                dest = r.destination or 'Unknown'
                top_destinations[dest] = top_destinations.get(dest, 0) + 1

        top_destinations = sorted(top_destinations.items(), key=lambda x: x[1], reverse=True)[:10]

        count_by_activity = {}
        for r in records:
            act = r.activity_type or 'Unknown'
            count_by_activity[act] = count_by_activity.get(act, 0) + 1
            
        # -- Destination / Activity --------------------------------   
        top_routes = {}
        for r in records:
            try:
                jd = json.loads(r.json_data or '{}')
                origin = jd.get('origin') or 'Unknown'
            except:
                origin = 'Unknown'

            try:
                dest_list = json.loads(r.destination or '[]')
                for item in dest_list:
                    dest = item[0] if isinstance(item, list) and item else str(item)
                    route = f"{origin} - {dest}"
                    top_routes[route] = top_routes.get(route, 0) + 1
            except:
                dest = r.destination or 'Unknown'
                route = f"{origin} - {dest}"
                top_routes[route] = top_routes.get(route, 0) + 1

        top_routes = sorted(top_routes.items(), key=lambda x: x[1], reverse=True)[:10]
        
        
        # -- Response ----------------------------------------------
        return jsonify({
            'type': 'success',
            'data': {
                'kpi': {
                    'total_records': total_records,
                    'total_liters': round(total_liters, 2),
                    'liters_by_status': liters_by_status,
                    'count_by_status': count_by_status,
                    'count_by_type': count_by_type,
                },
                'vehicle': {
                    'top_by_liters': top_vehicles_by_liters,
                    'top_by_count': top_vehicles_by_count,
                    'avg_liters': avg_liters_per_vehicle,
                },
                'driver': {
                    'top_by_count': top_drivers_by_count,
                    'top_by_liters': top_drivers_by_liters,
                },
                'time': {
                    'count_by_month': dict(sorted(count_by_month.items())),
                    'liters_by_month': dict(sorted(liters_by_month.items())),
                    'count_by_day': dict(sorted(count_by_day.items())),
                },
                'shortage_over': {
                    'shortage_count': shortage_count,
                    'over_count': over_count,
                    'shortage_by_vehicle': sorted(shortage_by_vehicle.items(), key=lambda x: x[1], reverse=True)[:10],
                    'shortage_by_driver': sorted(shortage_by_driver.items(), key=lambda x: x[1], reverse=True)[:10],
                },
                'destination_activity': {
                    'top_destinations': top_destinations,
                    'top_routes': top_routes,
                    'count_by_activity': count_by_activity,
                },
            }
        })

    except Exception as e:
        db.session.rollback()
        print(str(e))
        return jsonify({'type': 'error', 'message': str(e)})
        

# Dashboard stats for Purchase Request Data ================================
@api_handles.route('/get_purchase_request_stats', methods=['POST', 'GET'])
@login_required
def get_purchase_request_stats():
    try:
        data = json.loads(request.form.get('form_data', '{}'))
        year_range = request.form.get("year_ranges") or "2000-01, 2027-01"
        year_range = [y.strip() for y in year_range.split(",")]

        query = db.session.query(
            PurchaseRequests.purchase_id,
            PurchaseRequests.type,
            PurchaseRequests.items,
            PurchaseRequests.approved_by,
            PurchaseRequests.requested_by,
            PurchaseRequests.total_amount,
            PurchaseRequests.status,
            PurchaseRequests.date_approved,
            PurchaseRequests.date_completed,
            PurchaseRequests.date_required,
            PurchaseRequests.date,
            Company.name.label('company_name'),
            Department.name.label('department_name'),
        ).join(Company, PurchaseRequests.company_id == Company.id, isouter=True) \
         .join(Department, PurchaseRequests.department_id == Department.id, isouter=True)

        if year_range and len(year_range) == 2:
            start_year, start_month = map(int, year_range[0].split("-"))
            end_year, end_month = map(int, year_range[1].split("-"))

            start_date = datetime(start_year, start_month, 1)
            last_day = calendar.monthrange(end_year, end_month)[1]
            end_date = datetime(end_year, end_month, last_day, 23, 59, 59)

            query = query.filter(
                PurchaseRequests.date >= start_date,
                PurchaseRequests.date <= end_date
            )

        records = query.all()

        # -- helpers ----------------------------------------------
        def to_amount(val):
            try:
                return float(val)
            except:
                return 0.0

        def parse_date_str(val):
            if not val:
                return None
            v = str(val).strip()
            if not v or v.lower() in ('none', 'n/a', '--'):
                return None
            for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d', '%m/%d/%Y %H:%M:%S', '%m/%d/%Y', '%B %d, %Y'):
                try:
                    return datetime.strptime(v, fmt)
                except ValueError:
                    continue
            return None

        def parse_items(raw):
            try:
                items = json.loads(raw or '[]')
                return items if isinstance(items, list) else []
            except:
                return []

        now = manila_time().replace(tzinfo=None)

        # -- KPI / Status / Type ------------------------------------
        total_records = len(records)
        total_amount_sum = sum(to_amount(r.total_amount) for r in records)

        count_by_status = {}
        amount_by_status = {}
        count_by_type = {}
        for r in records:
            s = r.status or 'Unknown'
            t = r.type or 'Unknown'
            amt = to_amount(r.total_amount)
            count_by_status[s] = count_by_status.get(s, 0) + 1
            amount_by_status[s] = amount_by_status.get(s, 0.0) + amt
            count_by_type[t] = count_by_type.get(t, 0) + 1

        # -- Spend ----------------------------------------------------
        amount_by_month = {}
        count_by_month = {}
        amount_by_department = {}
        amount_by_company = {}
        dept_counts = {}
        type_counts = {}
        amount_by_type = {}
        amount_by_month_department = {}

        for r in records:
            amt = to_amount(r.total_amount)
            dept = r.department_name or 'Unknown'
            comp = r.company_name or 'Unknown'
            t = r.type or 'Unknown'

            if r.date:
                month_key = r.date.strftime('%Y-%m')
                amount_by_month[month_key] = amount_by_month.get(month_key, 0.0) + amt
                count_by_month[month_key] = count_by_month.get(month_key, 0) + 1
                amount_by_month_department.setdefault(dept, {})
                amount_by_month_department[dept][month_key] = amount_by_month_department[dept].get(month_key, 0.0) + amt

            amount_by_department[dept] = amount_by_department.get(dept, 0.0) + amt
            amount_by_company[comp] = amount_by_company.get(comp, 0.0) + amt
            dept_counts[dept] = dept_counts.get(dept, 0) + 1
            type_counts[t] = type_counts.get(t, 0) + 1
            amount_by_type[t] = amount_by_type.get(t, 0.0) + amt

        avg_amount_by_department = {k: round(amount_by_department[k] / dept_counts[k], 2) for k in amount_by_department}
        avg_amount_by_type = {k: round(amount_by_type[k] / type_counts[k], 2) for k in amount_by_type}
        for dept in amount_by_month_department:
            amount_by_month_department[dept] = dict(sorted(amount_by_month_department[dept].items()))

        # -- Turnaround / Efficiency -----------------------------------
        approval_lags, completion_lags = [], []
        approval_lag_by_department, completion_lag_by_department = {}, {}

        for r in records:
            dept = r.department_name or 'Unknown'
            created = r.date.replace(tzinfo=None) if r.date else None
            approved = parse_date_str(r.date_approved)
            completed = parse_date_str(r.date_completed)

            if created and approved:
                lag = (approved - created).days
                approval_lags.append(lag)
                approval_lag_by_department.setdefault(dept, []).append(lag)

            if approved and completed:
                lag2 = (completed - approved).days
                completion_lags.append(lag2)
                completion_lag_by_department.setdefault(dept, []).append(lag2)

        avg_approval_lag_days = round(sum(approval_lags) / len(approval_lags), 2) if approval_lags else None
        avg_completion_lag_days = round(sum(completion_lags) / len(completion_lags), 2) if completion_lags else None
        avg_approval_lag_by_department = {k: round(sum(v) / len(v), 2) for k, v in approval_lag_by_department.items()}
        avg_completion_lag_by_department = {k: round(sum(v) / len(v), 2) for k, v in completion_lag_by_department.items()}

        overdue_count, on_time_count = 0, 0
        overdue_by_department, on_time_by_department = {}, {}

        for r in records:
            dept = r.department_name or 'Unknown'
            required = parse_date_str(r.date_required)
            completed = parse_date_str(r.date_completed)
            if not required:
                continue
            reference = completed or now
            if reference > required:
                overdue_count += 1
                overdue_by_department[dept] = overdue_by_department.get(dept, 0) + 1
            else:
                on_time_count += 1
                on_time_by_department[dept] = on_time_by_department.get(dept, 0) + 1

        aging_buckets = {'0-3': 0, '4-7': 0, '8+': 0}
        for r in records:
            if parse_date_str(r.date_completed) or not r.date:
                continue
            days_open = (now - r.date.replace(tzinfo=None)).days
            key = '0-3' if days_open <= 3 else '4-7' if days_open <= 7 else '8+'
            aging_buckets[key] += 1

        # -- Items ------------------------------------------------------
        item_count, item_spend = {}, {}
        total_item_lines = 0
        for r in records:
            items = parse_items(r.items)
            total_item_lines += len(items)
            for it in items:
                if not isinstance(it, list) or len(it) < 5:
                    continue
                name = it[0] or 'Unknown'
                item_count[name] = item_count.get(name, 0) + 1
                item_spend[name] = item_spend.get(name, 0.0) + to_amount(it[4])

        top_items_by_count = sorted(item_count.items(), key=lambda x: x[1], reverse=True)[:10]
        top_items_by_spend = sorted(item_spend.items(), key=lambda x: x[1], reverse=True)[:10]
        avg_items_per_request = round(total_item_lines / total_records, 2) if total_records else 0

        # -- People -------------------------------------------------------
        requester_count, requester_amount = {}, {}
        for r in records:
            amt = to_amount(r.total_amount)
            req = r.requested_by or 'Unknown'
            requester_count[req] = requester_count.get(req, 0) + 1
            requester_amount[req] = requester_amount.get(req, 0.0) + amt

        approver_count, approver_amount, approver_role_count = {}, {}, {}
        for r in records:
            amt = to_amount(r.total_amount)
            approvers = parse_approvers(r.approved_by)
            if not approvers:
                approver_count['Unassigned'] = approver_count.get('Unassigned', 0) + 1
                approver_amount['Unassigned'] = approver_amount.get('Unassigned', 0.0) + amt
                continue
            for entry in approvers:
                if isinstance(entry, list) and len(entry) >= 2:
                    role, name = entry[0] or 'Unknown', entry[1] or 'Unknown'
                else:
                    role, name = 'Unknown', str(entry)
                approver_count[name] = approver_count.get(name, 0) + 1
                approver_amount[name] = approver_amount.get(name, 0.0) + amt
                approver_role_count[role] = approver_role_count.get(role, 0) + 1

        top_requesters_by_count = sorted(requester_count.items(), key=lambda x: x[1], reverse=True)[:10]
        top_requesters_by_amount = sorted(requester_amount.items(), key=lambda x: x[1], reverse=True)[:10]
        approver_workload_count = sorted(approver_count.items(), key=lambda x: x[1], reverse=True)[:10]
        approver_workload_amount = sorted(approver_amount.items(), key=lambda x: x[1], reverse=True)[:10]


        # -- Approval funnel ------------------------------------------------
        status_by_department = {}
        for r in records:
            dept = r.department_name or 'Unknown'
            s = r.status or 'Unknown'
            status_by_department.setdefault(dept, {})
            status_by_department[dept][s] = status_by_department[dept].get(s, 0) + 1

        # -- Seasonality --------------------------------------------------
        sorted_months = sorted(amount_by_month.items())
        mom_change_pct = {}
        for i in range(1, len(sorted_months)):
            prev_month, prev_amt = sorted_months[i - 1]
            cur_month, cur_amt = sorted_months[i]
            mom_change_pct[cur_month] = round(((cur_amt - prev_amt) / prev_amt) * 100, 2) if prev_amt else None

        count_by_weekday = {}
        for r in records:
            if r.date:
                wd = r.date.strftime('%A')
                count_by_weekday[wd] = count_by_weekday.get(wd, 0) + 1

        # -- Response -------------------------------------------------------
        return jsonify({
            'type': 'success',
            'data': {
                'kpi': {
                    'total_records': total_records,
                    'total_amount': round(total_amount_sum, 2),
                    'count_by_status': count_by_status,
                    'amount_by_status': {k: round(v, 2) for k, v in amount_by_status.items()},
                    'count_by_type': count_by_type,
                },
                'spend': {
                    'amount_by_month': dict(sorted(amount_by_month.items())),
                    'count_by_month': dict(sorted(count_by_month.items())),
                    'amount_by_department': {k: round(v, 2) for k, v in amount_by_department.items()},
                    'amount_by_company': {k: round(v, 2) for k, v in amount_by_company.items()},
                    'avg_amount_by_department': avg_amount_by_department,
                    'avg_amount_by_type': avg_amount_by_type,
                    'amount_by_month_department': amount_by_month_department,
                },
                'turnaround': {
                    'avg_approval_lag_days': avg_approval_lag_days,
                    'avg_completion_lag_days': avg_completion_lag_days,
                    'avg_approval_lag_by_department': avg_approval_lag_by_department,
                    'avg_completion_lag_by_department': avg_completion_lag_by_department,
                    'overdue_count': overdue_count,
                    'on_time_count': on_time_count,
                    'overdue_by_department': overdue_by_department,
                    'on_time_by_department': on_time_by_department,
                    'aging_pending_buckets': aging_buckets,
                },
                'items': {
                    'top_by_count': top_items_by_count,
                    'top_by_spend': top_items_by_spend,
                    'avg_items_per_request': avg_items_per_request,
                },
                'people': {
                    'top_requesters_by_count': top_requesters_by_count,
                    'top_requesters_by_amount': top_requesters_by_amount,
                    'approver_workload_count': approver_workload_count,
                    'approver_workload_amount': approver_workload_amount,
                },
                'approval_funnel': {
                    'status_by_department': status_by_department,
                },
                'seasonality': {
                    'mom_change_pct': mom_change_pct,
                    'count_by_weekday': count_by_weekday,
                },
            }
        })

    except Exception as e:
        db.session.rollback()
        print(str(e))
        return jsonify({'type': 'error', 'message': str(e)})


# Dashboard stats for Purchase Order Data ================================
@api_handles.route('/get_purchase_order_stats', methods=['POST', 'GET'])
@login_required
def get_purchase_order_stats():
    try:
        year_range = request.form.get("year_ranges") or "2000-01, 2027-01"
        year_range = [y.strip() for y in year_range.split(",")]

        query = db.session.query(
            PurchaseOrder.order_id,
            PurchaseOrder.po_no,
            PurchaseOrder.items,
            PurchaseOrder.supplier_name,
            PurchaseOrder.payment_terms,
            PurchaseOrder.prepared_by,
            PurchaseOrder.approved_by,
            PurchaseOrder.total_amount,
            PurchaseOrder.status,
            PurchaseOrder.date,
            Company.name.label('company_name'),
            Department.name.label('department_name'),
        ).join(Company, PurchaseOrder.company_id == Company.id, isouter=True) \
         .join(Department, PurchaseOrder.department_id == Department.id, isouter=True) \
         .filter(PurchaseOrder.type == "standalone")

        if not is_admin(1,2): #Filter out if not admin or super admin
            query = query.filter(PurchaseOrder.user_id == current_user.user_id)

        if year_range and len(year_range) == 2:
            start_year, start_month = map(int, year_range[0].split("-"))
            end_year, end_month = map(int, year_range[1].split("-"))

            start_date = datetime(start_year, start_month, 1)
            last_day = calendar.monthrange(end_year, end_month)[1]
            end_date = datetime(end_year, end_month, last_day, 23, 59, 59)

            query = query.filter(
                PurchaseOrder.date >= start_date,
                PurchaseOrder.date <= end_date
            )

        records = query.all()

        def to_amount(val):
            try:
                return float(val)
            except (TypeError, ValueError):
                return 0.0

        def parse_items(raw):
            try:
                items = json.loads(raw or '[]')
                return items if isinstance(items, list) else []
            except (TypeError, ValueError):
                return []

        def parse_terms(raw):
            if not raw:
                return []
            try:
                terms = json.loads(raw)
                if isinstance(terms, list):
                    return [str(t).strip() for t in terms if str(t).strip()]
                return [str(terms).strip()]
            except (TypeError, ValueError):
                return [str(raw).strip()]

        def top(d, n=10):
            return [[k, round(v, 2)] for k, v in sorted(d.items(), key=lambda x: x[1], reverse=True)[:n]]

        now = manila_time().replace(tzinfo=None)

        total_records = len(records)
        total_amount_sum = 0.0
        count_by_status, amount_by_status = {}, {}
        amount_by_month, count_by_month = {}, {}
        amount_by_department, dept_counts = {}, {}
        amount_by_company = {}
        amount_by_month_department = {}
        supplier_count, supplier_amount = {}, {}
        terms_count = {}
        item_count, item_spend = {}, {}
        total_item_lines = 0
        preparer_count, preparer_amount = {}, {}
        approver_count, approver_amount = {}, {}
        status_by_department = {}
        count_by_weekday = {}
        aging_buckets = {'0-3': 0, '4-7': 0, '8+': 0}

        for r in records:
            amt = to_amount(r.total_amount)
            status = r.status or 'pending'
            dept = r.department_name or 'Unknown'
            comp = r.company_name or 'Unknown'
            supplier = (r.supplier_name or '').strip() or 'Unknown'
            preparer = (r.prepared_by or '').strip() or 'Unknown'
            approver = (r.approved_by or '').strip() or 'Unassigned'

            total_amount_sum += amt
            count_by_status[status] = count_by_status.get(status, 0) + 1
            amount_by_status[status] = amount_by_status.get(status, 0.0) + amt

            amount_by_department[dept] = amount_by_department.get(dept, 0.0) + amt
            dept_counts[dept] = dept_counts.get(dept, 0) + 1
            amount_by_company[comp] = amount_by_company.get(comp, 0.0) + amt

            status_by_department.setdefault(dept, {})
            status_by_department[dept][status] = status_by_department[dept].get(status, 0) + 1

            supplier_count[supplier] = supplier_count.get(supplier, 0) + 1
            supplier_amount[supplier] = supplier_amount.get(supplier, 0.0) + amt

            for term in parse_terms(r.payment_terms):
                terms_count[term] = terms_count.get(term, 0) + 1

            preparer_count[preparer] = preparer_count.get(preparer, 0) + 1
            preparer_amount[preparer] = preparer_amount.get(preparer, 0.0) + amt
            approver_count[approver] = approver_count.get(approver, 0) + 1
            approver_amount[approver] = approver_amount.get(approver, 0.0) + amt

            items = parse_items(r.items)
            total_item_lines += len(items)
            for it in items:
                if not isinstance(it, list) or len(it) < 5:
                    continue
                name = it[0] or 'Unknown'
                item_count[name] = item_count.get(name, 0) + 1
                item_spend[name] = item_spend.get(name, 0.0) + to_amount(it[4])

            if r.date:
                created = r.date.replace(tzinfo=None)
                month_key = r.date.strftime('%Y-%m')
                amount_by_month[month_key] = amount_by_month.get(month_key, 0.0) + amt
                count_by_month[month_key] = count_by_month.get(month_key, 0) + 1
                amount_by_month_department.setdefault(dept, {})
                amount_by_month_department[dept][month_key] = amount_by_month_department[dept].get(month_key, 0.0) + amt

                weekday = r.date.strftime('%A')
                count_by_weekday[weekday] = count_by_weekday.get(weekday, 0) + 1

                if status != 'processed':
                    days_open = (now - created).days
                    key = '0-3' if days_open <= 3 else '4-7' if days_open <= 7 else '8+'
                    aging_buckets[key] += 1

        avg_amount_by_department = {k: round(amount_by_department[k] / dept_counts[k], 2) for k in amount_by_department}
        for dept in amount_by_month_department:
            amount_by_month_department[dept] = dict(sorted(amount_by_month_department[dept].items()))

        sorted_months = sorted(amount_by_month.items())
        mom_change_pct = {}
        for i in range(1, len(sorted_months)):
            prev_month, prev_amt = sorted_months[i - 1]
            cur_month, cur_amt = sorted_months[i]
            mom_change_pct[cur_month] = round(((cur_amt - prev_amt) / prev_amt) * 100, 2) if prev_amt else None

        avg_order_value = round(total_amount_sum / total_records, 2) if total_records else 0
        avg_items_per_order = round(total_item_lines / total_records, 2) if total_records else 0

        return jsonify({
            'type': 'success',
            'data': {
                'kpi': {
                    'total_records': total_records,
                    'total_amount': round(total_amount_sum, 2),
                    'avg_order_value': avg_order_value,
                    'count_by_status': count_by_status,
                    'amount_by_status': {k: round(v, 2) for k, v in amount_by_status.items()},
                },
                'spend': {
                    'amount_by_month': dict(sorted(amount_by_month.items())),
                    'count_by_month': dict(sorted(count_by_month.items())),
                    'amount_by_department': {k: round(v, 2) for k, v in amount_by_department.items()},
                    'amount_by_company': {k: round(v, 2) for k, v in amount_by_company.items()},
                    'avg_amount_by_department': avg_amount_by_department,
                    'amount_by_month_department': amount_by_month_department,
                },
                'suppliers': {
                    'unique_suppliers': len(supplier_count),
                    'top_by_count': top(supplier_count),
                    'top_by_spend': top(supplier_amount),
                    'payment_terms_count': dict(sorted(terms_count.items(), key=lambda x: x[1], reverse=True)),
                },
                'items': {
                    'top_by_count': top(item_count),
                    'top_by_spend': top(item_spend),
                    'avg_items_per_order': avg_items_per_order,
                },
                'people': {
                    'top_preparers_by_count': top(preparer_count),
                    'top_preparers_by_amount': top(preparer_amount),
                    'approver_workload_count': top(approver_count),
                    'approver_workload_amount': top(approver_amount),
                },
                'approval_funnel': {
                    'status_by_department': status_by_department,
                    'aging_open_buckets': aging_buckets,
                },
                'seasonality': {
                    'mom_change_pct': mom_change_pct,
                    'count_by_weekday': count_by_weekday,
                },
            }
        })

    except Exception as e:
        db.session.rollback()
        print(str(e))
        return jsonify({'type': 'error', 'message': str(e)})


def parse_approvers(raw):
    try:
        approvers = json.loads(raw or '[]')
        return approvers if isinstance(approvers, list) else []
    except:
        return []        
# ===========================-----
# Dashboard API End
# ================================








# ================================
# Vehicles Section
# ================================
@api_handles.route('/save_vehicle', methods=['POST'])
@login_required
def save_vehicle():

    if not is_admin():
        return {"type": "error", "message": "No permission to perform this action"}

    try:
        plate_no = request.form.get("plate_no")
        average_km = request.form.get("average_km")
        description = request.form.get("description")
        capacity_l = request.form.get("capacity_l")
        misc = request.form.get("misc") or "{}"
        fuel_type = request.form.get("fuel_type") or "{}"

        if not plate_no:
            return {"type": "error", "message": "Missing required fields"}

        new_vehicle = Vehicles(
            plate_no=plate_no,
            average_km=average_km,
            capacity_l=capacity_l,
            description=description,
            fuel_type=fuel_type,
            misc=misc
        )

        db.session.add(new_vehicle)
        db.session.commit()

        return {"type": "success", "message": "Vehicle saved successfully!"}

    except Exception as e:
        return {"type": "error", "message": str(e)}




@api_handles.route('/list_vehicles', methods=['POST', 'GET'])
@login_required
def list_vehicles():
    try:
        current_page = int(request.form.get("page") or 1)
    except ValueError:
        current_page = 1

    per_page = 20

    query = db.session.query(Vehicles)

    # Search
    search = request.form.get("search")
    if search:
        search_term = f"%{search}%"
        query = query.filter(
            db.or_(
                Vehicles.plate_no.ilike(search_term),
                Vehicles.description.ilike(search_term),
                Vehicles.misc.ilike(search_term)
            )
        )

    # Sorting
    sortby = request.form.get("sort")
    order = request.form.get("order_by", "asc").lower()

    sortable_columns = {
        "id": Vehicles.id,
        "plate_no": Vehicles.plate_no,
        "average_km": Vehicles.average_km,
        "description": Vehicles.description,
        "capacity_l": Vehicles.capacity_l,
        "misc": Vehicles.misc,
        "fuel_type": Vehicles.fuel_type,
        "date": Vehicles.date
    }

    if sortby in sortable_columns:
        sort_column = sortable_columns[sortby]
        if order == "desc":
            query = query.order_by(desc(sort_column))
        else:
            query = query.order_by(asc(sort_column))
    else:
        query = query.order_by(Vehicles.id.asc())

    # Pagination
    pagination = query.paginate(page=current_page, per_page=per_page, error_out=False)

    results = pagination.items
    total_pages = pagination.pages
    total_results = pagination.total

    vehicle_list = []

    for vehicle in results:
        vehicle_list.append({
            "id": vehicle.id,
            "plate_no": vehicle.plate_no,
            "average_km": vehicle.average_km,
            "description": vehicle.description,
            "capacity_l": vehicle.capacity_l,
            "fuel_type": vehicle.fuel_type,
            "misc": vehicle.misc,
            "date": vehicle.date.strftime("%Y-%m-%d %H:%M:%S") if vehicle.date else None
        })

    return {
        "type": "success",
        "vehicles": vehicle_list,
        "pagination_data": {
            "current_page": current_page,
            "total_pages": total_pages,
            "total_results": total_results
        }
    }



@api_handles.route('/get_vehicle_by_id', methods=['POST'])
@login_required
def get_vehicle_by_id():

    try:
        vehicle_id = request.form.get("vehicle_id")
        if not vehicle_id:
            return {"type": "error", "message": "Missing vehicle_id"}

        vehicle = Vehicles.query.get(int(vehicle_id))
        if not vehicle:
            return {"type": "error", "message": "Vehicle not found"}

        vehicle_data = {
            "id": vehicle.id,
            "plate_no": vehicle.plate_no,
            "average_km": vehicle.average_km,
            "description": vehicle.description,
            "capacity_l": vehicle.capacity_l,
            "misc": vehicle.misc,
            "fuel_type": vehicle.fuel_type,
            "date": vehicle.date.strftime("%Y-%m-%d %H:%M:%S") if vehicle.date else None
        }

        return {"type": "success", "vehicle": vehicle_data}

    except Exception as e:
        return {"type": "error", "message": str(e)}



@api_handles.route('/update_vehicle', methods=['POST'])
@login_required
def update_vehicle():

    if not is_admin():
        return {"type": "error", "message": "No permission to perform this action"}

    try:
        vehicle_id = request.form.get("vehicle_id")
        if not vehicle_id:
            return {"type": "error", "message": "Missing vehicle_id"}

        vehicle = Vehicles.query.get(int(vehicle_id))
        if not vehicle:
            return {"type": "error", "message": "Vehicle not found"}

        plate_no = request.form.get("plate_no")
        average_km = request.form.get("average_km")
        description = request.form.get("description")
        capacity_l = request.form.get("capacity_l")
        misc = request.form.get("misc")
        fuel_type = request.form.get("fuel_type")

        if plate_no:
            vehicle.plate_no = plate_no

        if average_km is not None:
            vehicle.average_km = average_km

        if description is not None:
            vehicle.description = description        
            
        if capacity_l is not None:
            vehicle.capacity_l = capacity_l

        if misc is not None:
            vehicle.misc = misc

        if fuel_type is not None:
            vehicle.fuel_type = fuel_type

        db.session.commit()

        return {"type": "success", "message": "Vehicle updated successfully!"}

    except Exception as e:
        return {"type": "error", "message": str(e)}




@api_handles.route('/remove_vehicle', methods=['POST'])
@login_required
def remove_vehicle():

    if not is_admin():
        return {"type": "error", "message": "No permission to perform this action"}

    try:
        vehicle_id = request.form.get("vehicle_id")
        if not vehicle_id:
            return {"type": "error", "message": "Missing vehicle_id"}

        vehicle = Vehicles.query.get(int(vehicle_id))
        if not vehicle:
            return {"type": "error", "message": "Vehicle not found"}

        db.session.delete(vehicle)
        db.session.commit()

        return {"type": "success", "message": "Vehicle removed successfully!"}

    except Exception as e:
        return {"type": "error", "message": str(e)}

# ================================
# Vehicles Section End
# ================================


# ================================
# Driver Crew Section
# ================================
@api_handles.route('/save_driver_crew', methods=['POST'])
@login_required
def save_driver_crew():

    if not is_admin():
        return {"type": "error", "message": "No permission to perform this action"}

    try:
        name = request.form.get("name")
        position = request.form.get("position") or None
        department_id = request.form.get("department_id") or 0
        description = request.form.get("description") or ""
        status = request.form.get("status")
        misc = request.form.get("misc") or "{}"

        if not name:
            return {"type": "error", "message": "Missing required fields"}

        new_driver_crew =DriverCrew(
            name=name,
            position=position,
            department_id=department_id,
            description=description,
            status=status,
            misc=misc
        )

        db.session.add(new_driver_crew)
        db.session.commit()

        return {"type": "success", "message": "Driver/Crew saved successfully!"}

    except Exception as e:
        return {"type": "error", "message": str(e)}




@api_handles.route('/list_driver_crew', methods=['POST', 'GET'])
@login_required
def list_driver_crew():
    try:
        current_page = int(request.form.get("page") or 1)
    except ValueError:
        current_page = 1

    per_page = 20

    query = db.session.query(DriverCrew)

    # Filters
    filters_raw = request.form.get("filters")
    if filters_raw:
        try:
            filters = json.loads(filters_raw)

            if 'status' in filters and filters['status']:
                query = query.filter(DriverCrew.status == filters['status'])

            if 'position' in filters and filters['position']:
                query = query.filter(DriverCrew.position == filters['position'])

            if 'department_id' in filters and filters['department_id']:
                query = query.filter(DriverCrew.department_id == int(filters['department_id']))

        except json.JSONDecodeError:
            pass

    # Search
    search = request.form.get("search")
    if search:
        search_term = f"%{search}%"
        query = query.filter(
            db.or_(
               DriverCrew.name.ilike(search_term),
               DriverCrew.position.ilike(search_term),
               DriverCrew.description.ilike(search_term),
               DriverCrew.misc.ilike(search_term)
            )
        )

    # Sorting
    sortby = request.form.get("sort")
    order = request.form.get("order_by", "asc").lower()

    sortable_columns = {
        "id":DriverCrew.id,
        "name":DriverCrew.name,
        "position":DriverCrew.position,
        "department_id":DriverCrew.department_id,
        "status":DriverCrew.status,
        "date":DriverCrew.date
    }

    if sortby in sortable_columns:
        sort_column = sortable_columns[sortby]
        if order == "desc":
            query = query.order_by(desc(sort_column))
        else:
            query = query.order_by(asc(sort_column))
    else:
        query = query.order_by(DriverCrew.id.asc())

    # Pagination
    pagination = query.paginate(page=current_page, per_page=per_page, error_out=False)

    results = pagination.items
    total_pages = pagination.pages
    total_results = pagination.total

    driver_crew_list = []

    for crew in results:
        driver_crew_list.append({
            "id": crew.id,
            "name": crew.name,
            "position": crew.position,
            "department_id": crew.department_id,
            "description": crew.description,
            "status": crew.status,
            "misc": crew.misc,
            "date": crew.date.strftime("%Y-%m-%d %H:%M:%S") if crew.date else None
        })

    return {
        "type": "success",
        "driver_crew": driver_crew_list,
        "pagination_data": {
            "current_page": current_page,
            "total_pages": total_pages,
            "total_results": total_results
        }
    }




@api_handles.route('/get_driver_crew_by_id', methods=['POST'])
@login_required
def get_driver_crew_by_id():

    try:
        crew_id = request.form.get("crew_id")
        if not crew_id:
            return {"type": "error", "message": "Missing crew_id"}

        crew =DriverCrew.query.get(int(crew_id))
        if not crew:
            return {"type": "error", "message": "Driver/Crew not found"}

        crew_data = {
            "id": crew.id,
            "name": crew.name,
            "position": crew.position,
            "department_id": crew.department_id,
            "description": crew.description,
            "status": crew.status,
            "misc": crew.misc,
            "date": crew.date.strftime("%Y-%m-%d %H:%M:%S") if crew.date else None
        }

        return {"type": "success", "driver_crew": crew_data}

    except Exception as e:
        return {"type": "error", "message": str(e)}




@api_handles.route('/update_driver_crew', methods=['POST'])
@login_required
def update_driver_crew():

    if not is_admin():
        return {"type": "error", "message": "No permission to perform this action"}

    try:
        crew_id = request.form.get("crew_id")
        if not crew_id:
            return {"type": "error", "message": "Missing crew_id"}

        crew =DriverCrew.query.get(int(crew_id))
        if not crew:
            return {"type": "error", "message": "Driver/Crew not found"}

        name = request.form.get("name")
        position = request.form.get("position")
        department_id = request.form.get("department_id")
        description = request.form.get("description")
        status = request.form.get("status")
        # misc = request.form.get("misc")

        if name:
            crew.name = name

        if position is not None:
            crew.position = position

        if department_id is not None:
            crew.department_id = department_id

        if description is not None:
            crew.description = description

        if status is not None:
            crew.status = status

        # if misc is not None:
            # crew.misc = misc

        db.session.commit()

        return {"type": "success", "message": "Driver/Crew updated successfully!"}

    except Exception as e:
        return {"type": "error", "message": str(e)}




@api_handles.route('/remove_driver_crew', methods=['POST'])
@login_required
def remove_driver_crew():

    if not is_admin():
        return {"type": "error", "message": "No permission to perform this action"}

    try:
        crew_id = request.form.get("crew_id")
        if not crew_id:
            return {"type": "error", "message": "Missing crew_id"}

        crew =DriverCrew.query.get(int(crew_id))
        if not crew:
            return {"type": "error", "message": "Driver/Crew not found"}

        db.session.delete(crew)
        db.session.commit()

        return {"type": "success", "message": "Driver/Crew removed successfully!"}

    except Exception as e:
        return {"type": "error", "message": str(e)}

# ================================
# Driver Crew Section End
# ================================



# ================================
# Fuel Requisition Section
# ================================
@api_handles.route('/list_fuel_req_files', methods=['POST', 'GET'])
@login_required
def list_fuel_req_files():
    try:
        current_page = int(request.form.get("page") or 1)
    except ValueError:
        current_page = 1

    per_page = 20

    # Join Vehicles and DriverCrew
    query = db.session.query(
        FuelRequisitionRecords,
        Vehicles.plate_no.label("vehicle_plate_no"),
        Vehicles.description.label("vehicle_description"),
        DriverCrew.name.label("driver_name"),
        DriverCrew.position.label("driver_position"),
    ).outerjoin(
        Vehicles, FuelRequisitionRecords.vehicle_id == Vehicles.id
    ).outerjoin(
        DriverCrew, FuelRequisitionRecords.requested_by == DriverCrew.id
    )

    # Filters
    filters_raw = request.form.get("filters")
    if filters_raw:
        try:
            filters = json.loads(filters_raw)

            if 'type' in filters and filters['type']:
                query = query.filter(FuelRequisitionRecords.type == filters['type'])

            if 'activity_type' in filters and filters['activity_type']:
                query = query.filter(FuelRequisitionRecords.activity_type == filters['activity_type'])

            if 'branch_id' in filters and filters['branch_id']:
                query = query.filter(FuelRequisitionRecords.branch_id == filters['branch_id'])

            if 'vehicle_id' in filters and filters['vehicle_id']:
                query = query.filter(FuelRequisitionRecords.vehicle_id == int(filters['vehicle_id']))
                
            if filters.get("status"):
                if filters["status"] == "pending":
                    query = query.filter(
                        db.or_(
                            FuelRequisitionRecords.status == 'pending',
                            FuelRequisitionRecords.status.is_(None),
                            FuelRequisitionRecords.status == ''
                        )
                    )
                    
                else:
                    query = query.filter(FuelRequisitionRecords.status == filters['status'])
            

            if 'requested_by' in filters and filters['requested_by']:
                query = query.filter(FuelRequisitionRecords.requested_by == int(filters['requested_by']))

        except json.JSONDecodeError:
            pass

    # Search
    search = request.form.get("search")
    if search:
        search_term = f"%{search}%"
        query = query.filter(
            db.or_(
                FuelRequisitionRecords.type.ilike(search_term),
                FuelRequisitionRecords.supplier_vendor_name.ilike(search_term),
                FuelRequisitionRecords.activity_type.ilike(search_term),
                FuelRequisitionRecords.fuel_requisition_no.ilike(search_term),
                FuelRequisitionRecords.misc.ilike(search_term),
                FuelRequisitionRecords.invoice_no.ilike(search_term),
                Vehicles.plate_no.ilike(search_term),
                DriverCrew.name.ilike(search_term),
            )
        )

    # Sorting
    sortby = request.form.get("sort")
    order = request.form.get("order_by", "asc").lower()

    sortable_columns = {
        "id": FuelRequisitionRecords.id,
        "type": FuelRequisitionRecords.type,
        "fuel_requisition_no": FuelRequisitionRecords.fuel_requisition_no,
        "invoice_no": FuelRequisitionRecords.invoice_no,
        "branch_id": FuelRequisitionRecords.branch_id,
        "activity_type": FuelRequisitionRecords.activity_type,
        "no_of_ltrs": FuelRequisitionRecords.no_of_ltrs,
        "date": FuelRequisitionRecords.date,
        "vehicle": Vehicles.plate_no,
        "status": FuelRequisitionRecords.status,
        "vehicle_plate_no": Vehicles.plate_no,
        "driver": DriverCrew.name,
        "driver_name": DriverCrew.name,
    }

    if sortby in sortable_columns:
        sort_column = sortable_columns[sortby]
        if order == "desc":
            query = query.order_by(desc(sort_column))
        else:
            query = query.order_by(asc(sort_column))
    else:
        query = query.order_by(FuelRequisitionRecords.id.desc())

    # Pagination
    pagination = query.paginate(page=current_page, per_page=per_page, error_out=False)

    results = pagination.items
    total_pages = pagination.pages
    total_results = pagination.total

    fuel_req_list = []

    for record, vehicle_plate_no, vehicle_description, driver_name, driver_position in results:
        fuel_req_list.append({
            "id": record.id,
            "user_id": record.user_id,
            "vehicle_id": record.vehicle_id,
            "vehicle_plate_no": vehicle_plate_no,
            "fuel_requisition_no": record.fuel_requisition_no,
            "invoice_no": record.invoice_no,
            "vehicle_description": vehicle_description,
            "requested_by": record.requested_by,
            "driver_name": driver_name,
            "driver_position": driver_position,
            "type": record.type,
            "status": record.status,
            "branch_id": record.branch_id,
            "actual_fuel_beg_l": record.actual_fuel_beg_l,
            "actual_fuel_endl": record.actual_fuel_endl,
            "supplier_vendor_name": record.supplier_vendor_name,
            "no_of_ltrs": record.no_of_ltrs,
            "prev_costltr": record.prev_costltr,
            "activity_type": record.activity_type,
            "crewoccupants1": record.crewoccupants1,
            "crewoccupants2": record.crewoccupants2,
            "misc": record.misc,
            "date": record.date.strftime("%Y-%m-%d %H:%M:%S") if record.date else None
        })

    return {
        "type": "success",
        "fuel_req_files": fuel_req_list,
        "pagination_data": {
            "current_page": current_page,
            "total_pages": total_pages,
            "total_results": total_results
        }
    }
    
    
@api_handles.route('/save_fuel_req', methods=['POST'])
@login_required
def save_fuel_req():
    if not is_admin(1,3):
        return {"type": "error", "message": "No permission to perform this action"}
    try:
        fuel_data = request.form.get("form_data")
        if not fuel_data:
            return {"type": "error", "message": "Missing fuel_data"}

        data = json.loads(fuel_data)

        date_requested        = data.get("date_requested")
        fuel_requisition_no   = data.get("fuel_requisition_no")
        vehicle_id            = data.get("plate_no")
        requested_by          = data.get("driverrequested_by")
        branch_id             = data.get("branch_id")
        last_fuel_recordltrs  = data.get("last_fuel_recordltrs")
        actual_fuel_beg_l     = data.get("actual_fuel_beg_l")
        actual_fuel_endl      = data.get("actual_fuel_endl")
        supplier_vendor_name  = data.get("supplier_vendor_name")
        no_of_ltrs            = data.get("no_of_ltrs")
        prev_costltr          = data.get("prev_costltr")
        activity_type         = data.get("activity_type")
        crewoccupants1        = data.get("crewoccupants1")
        crewoccupants2        = data.get("crewoccupants2")
        destination           = data.get("destination")
        so_theoactl_end_l     = data.get("so_theoactl_end_l", None)
        invoice_no     = data.get("invoice_no", None)
        
        if so_theoactl_end_l is not None:
            s = str(so_theoactl_end_l).strip()
            if s.startswith("(") and s.endswith(")"):
                so_theoactl_end_l = float(s[1:-1])
            else:
                so_theoactl_end_l = -float(s)
        
        if not vehicle_id:
            return {"type": "error", "message": "Missing required fields"}

        new_fuel_req = FuelRequisitionRecords(
            user_id=current_user.user_id,
            vehicle_id=int(vehicle_id),
            fuel_requisition_no=(fuel_requisition_no),
            requested_by=int(requested_by) if requested_by else None,
            branch_id=branch_id,
            actual_fuel_beg_l=actual_fuel_beg_l,
            actual_fuel_endl=actual_fuel_endl,
            supplier_vendor_name=supplier_vendor_name,
            no_of_ltrs=no_of_ltrs,
            prev_costltr=prev_costltr,
            activity_type=activity_type,
            crewoccupants1=crewoccupants1,
            crewoccupants2=crewoccupants2,
            destination=destination,
            last_fuel_recordltrs=last_fuel_recordltrs,
            so_theoactl_end_l=so_theoactl_end_l,
            invoice_no=invoice_no,
            status=None,
            json_data=fuel_data,
            misc=None,
            date=datetime.strptime(date_requested, "%Y-%m-%d") if date_requested else manila_time()
        )

        db.session.add(new_fuel_req)
        db.session.commit()

        return {"type": "success", "message": "Fuel Requisition saved successfully!", "id": new_fuel_req.id}

    except Exception as e:
        return {"type": "error", "message": str(e)}



@api_handles.route('/fuel_requisition_update', methods=['POST'])
@login_required
def fuel_requisition_update_():
    if not is_admin(1,3):
        return {"type": "error", "message": "No permission to perform this action"}
    try:
        fuel_data = request.form.get("form_data")
        record_id = request.form.get("id")
        if not fuel_data or not record_id:
            return {"type": "error", "message": "Missing fuel_data or id"}
        data = json.loads(fuel_data)
        record = FuelRequisitionRecords.query.get(int(record_id))
        if not record:
            return {"type": "error", "message": "Record not found"}
        
        if (record.status == "approved"):
            return {"type": "error", "message": "You can no longer edit this Data"}
        
        if (record.user_id != current_user.user_id and not is_admin(1)):
            return {"type": "error", "message": "You can only edit your own records"}
        
        date_requested        = data.get("date_requested")
        fuel_requisition_no   = data.get("fuel_requisition_no")
        vehicle_id            = data.get("plate_no")
        requested_by          = data.get("driverrequested_by")
        branch_id             = data.get("branch_id")
        last_fuel_recordltrs  = data.get("last_fuel_recordltrs")
        actual_fuel_beg_l     = data.get("actual_fuel_beg_l")
        actual_fuel_endl      = data.get("actual_fuel_endl")
        supplier_vendor_name  = data.get("supplier_vendor_name")
        no_of_ltrs            = data.get("no_of_ltrs")
        prev_costltr          = data.get("prev_costltr")
        activity_type         = data.get("activity_type")
        crewoccupants1        = data.get("crewoccupants1")
        crewoccupants2        = data.get("crewoccupants2")
        invoice_no        = data.get("invoice_no")
        destination           = data.get("destination")
        so_theoactl_end_l     = data.get("so_theoactl_end_l", None)

        if so_theoactl_end_l is not None:
            s = str(so_theoactl_end_l).strip()
            if s.startswith("(") and s.endswith(")"):
                so_theoactl_end_l = float(s[1:-1])
            else:
                so_theoactl_end_l = -float(s)

        if not vehicle_id:
            return {"type": "error", "message": "Missing required fields"}

        record.vehicle_id          = int(vehicle_id)
        record.fuel_requisition_no = fuel_requisition_no
        record.requested_by        = int(requested_by) if requested_by else None
        record.branch_id           = branch_id
        record.last_fuel_recordltrs= last_fuel_recordltrs
        record.actual_fuel_beg_l   = actual_fuel_beg_l
        record.actual_fuel_endl    = actual_fuel_endl
        record.supplier_vendor_name= supplier_vendor_name
        record.no_of_ltrs          = no_of_ltrs
        record.prev_costltr        = prev_costltr
        record.activity_type       = activity_type
        record.crewoccupants1      = crewoccupants1
        record.crewoccupants2      = crewoccupants2
        record.invoice_no          = invoice_no
        record.destination         = destination
        record.so_theoactl_end_l   = so_theoactl_end_l
        record.json_data           = fuel_data
        record.date                = datetime.strptime(date_requested, "%Y-%m-%d") if date_requested else record.date

        db.session.commit()
        return {"type": "success", "message": "Fuel Requisition updated successfully!", "id": record.id}
    except Exception as e:
        db.session.rollback()
        return {"type": "error", "message": str(e)}



@api_handles.route('/get_latest_fuel_req_by_vehicle', methods=['POST','GET'])
@login_required
def get_latest_fuel_req_by_vehicle():
    try:
        vehicle_id = request.form.get("plate_no") or request.args.get("plate_no")
        fuel_request_date = request.form.get("date_requested") or request.args.get("date_requested")
        
        if not vehicle_id:
            return {"type": "error", "message": "Missing vehicle_id"}

        # Fetch vehicle details here
        vehicle = Vehicles.query.get(int(vehicle_id))
        if not vehicle:
            return {"type": "error", "message": "Vehicle not found"}
        

        if fuel_request_date:
            from datetime import datetime
            ref_date = datetime.strptime(fuel_request_date, "%Y-%m-%d")
        else:
            ref_date = None
        
        
        vehicle_data = {
            "id": vehicle.id,
            "plate_no": vehicle.plate_no,
            "average_km": vehicle.average_km,
            "description": vehicle.description,
            "capacity_l": vehicle.capacity_l,
            "fuel_type": vehicle.fuel_type,
            "misc": vehicle.misc,
        }

        # Get next insert ID
        last_record = FuelRequisitionRecords.query.order_by(FuelRequisitionRecords.id.desc()).first()
        next_id = (last_record.id + 1) if last_record else 1

        # Fetch latest fuel requisition record with driver join        
        query = db.session.query(
            FuelRequisitionRecords,
            DriverCrew.name.label("driver_name"),
            DriverCrew.position.label("driver_position")
        ).outerjoin(
            DriverCrew, FuelRequisitionRecords.requested_by == DriverCrew.id
        ).filter(
            FuelRequisitionRecords.vehicle_id == int(vehicle_id)
        )
        
        if ref_date:
            query = query.filter(FuelRequisitionRecords.date < ref_date)

        latest_record = query.order_by(FuelRequisitionRecords.date.desc()).first()
        
        # No recent record found, still return vehicle details
        if not latest_record:
            return {
                "type": "success",
                "has_recent": False,
                "next_id": next_id,
                "vehicle": vehicle_data,
                "latest_fuel_req": None
            }

        record, driver_name, driver_position = latest_record

        return {
            "type": "success",
            "has_recent": True,
            "next_id": next_id,
            "vehicle": vehicle_data,
            "latest_fuel_req": {
                "id": record.id,
                "vehicle_id": record.vehicle_id,
                "requested_by": record.requested_by,
                "driver_name": driver_name,
                "driver_position": driver_position,
                "branch_id": record.branch_id,
                "actual_fuel_beg_l": record.actual_fuel_beg_l,
                "actual_fuel_endl": record.actual_fuel_endl,
                "supplier_vendor_name": record.supplier_vendor_name,
                "no_of_ltrs": record.no_of_ltrs,
                "prev_costltr": record.prev_costltr,
                "activity_type": record.activity_type,
                "crewoccupants1": record.crewoccupants1,
                "crewoccupants2": record.crewoccupants2,
                "invoice_no": record.invoice_no,
                "last_fuel_recordltrs": record.last_fuel_recordltrs,
                "last_invoice_number": record.invoice_no,
                "status": record.status,
                "misc": record.misc,
                "date": record.date.strftime("%Y-%m-%d %H:%M:%S") if record.date else None
            }
        }

    except Exception as e:
        return {"type": "error", "message": str(e)}
        


@api_handles.route('/get_fuel_request_data_by_id', methods=['POST','GET'])
@login_required
def get_fuel_request_data_by_id():
    try:
        request_id = request.form.get("request_id") or request.args.get("request_id")
        if not request_id:
            return {"type": "error", "message": "Missing request_id"}

        # Fetch fuel requisition record with driver and vehicle join
        record_query = db.session.query(
            FuelRequisitionRecords,
            DriverCrew.name.label("driver_name"),
            DriverCrew.position.label("driver_position"),
            Vehicles.plate_no.label("vehicle_plate_no"),
            Vehicles.average_km.label("vehicle_average_km"),
            Vehicles.description.label("vehicle_description"),
            Vehicles.capacity_l.label("vehicle_capacity_l"),
            Vehicles.fuel_type.label("vehicle_fuel_type"),
            Vehicles.misc.label("vehicle_misc")
        ).outerjoin(
            DriverCrew, FuelRequisitionRecords.requested_by == DriverCrew.id
        ).outerjoin(
            Vehicles, FuelRequisitionRecords.vehicle_id == Vehicles.id
        ).filter(
            FuelRequisitionRecords.id == int(request_id)
        ).first()

        if not record_query:
            return {"type": "error", "message": "Fuel requisition record not found"}

        record, driver_name, driver_position, vehicle_plate_no, vehicle_average_km, vehicle_description, vehicle_capacity_l, vehicle_fuel_type, vehicle_misc = record_query

        return {
            "type": "success",
            "vehicle": {
                "id": record.vehicle_id,
                "plate_no": vehicle_plate_no,
                "average_km": vehicle_average_km,
                "description": vehicle_description,
                "capacity_l": vehicle_capacity_l,
                "fuel_type": vehicle_fuel_type,
                "misc": vehicle_misc,
            },
            "fuel_req": {
                "id": record.id,
                "vehicle_id": record.vehicle_id,
                "fuel_requisition_no": record.fuel_requisition_no,
                "invoice_no": record.invoice_no,
                "requested_by": record.requested_by,
                "driver_name": driver_name,
                "branch_id": record.branch_id,
                "actual_fuel_beg_l": record.actual_fuel_beg_l,
                "actual_fuel_endl": record.actual_fuel_endl,
                "supplier_vendor_name": record.supplier_vendor_name,
                "no_of_ltrs": record.no_of_ltrs,
                "prev_costltr": record.prev_costltr,
                "activity_type": record.activity_type,
                "destination": record.destination,
                "crewoccupants1": record.crewoccupants1,
                "crewoccupants2": record.crewoccupants2,
                "last_fuel_recordltrs": record.last_fuel_recordltrs,
                "status": record.status,
                "date": record.date.strftime("%Y-%m-%d %H:%M:%S") if record.date else None
            },
            "json_data": record.json_data
        }

    except Exception as e:
        return {"type": "error", "message": str(e)}       


 
@api_handles.route('/get_fuel_s_o', methods=['POST', 'GET'])
@login_required
def get_fuel_s_o():
    try:
        vehicle_id = request.form.get("vehicle_id") or request.args.get("vehicle_id")
        if not vehicle_id:
            return {"type": "error", "message": "Missing vehicle_id"}

        try:
            current_page = int(request.form.get("page") or request.args.get("page") or 1)
        except ValueError:
            current_page = 1

        per_page = post_per_page

        base_query = db.session.query(
            FuelRequisitionRecords,
            DriverCrew.name.label("driver_name"),
            DriverCrew.position.label("driver_position")
        ).outerjoin(
            DriverCrew, FuelRequisitionRecords.requested_by == DriverCrew.id
        ).filter(
            FuelRequisitionRecords.vehicle_id == int(vehicle_id),
            FuelRequisitionRecords.so_theoactl_end_l.isnot(None)
        ).order_by(
            FuelRequisitionRecords.date.desc()
        )

        pagination = base_query.paginate(page=current_page, per_page=per_page, error_out=False)
        
        # Fetch vehicle details
        vehicle = Vehicles.query.get(int(vehicle_id))
        if not vehicle:
            return {"type": "error", "message": "Vehicle not found"}

        vehicle_data = {
            "id": vehicle.id,
            "plate_no": vehicle.plate_no,
            "average_km": vehicle.average_km,
            "capacity_l": vehicle.capacity_l,
            "description": vehicle.description,
            "misc": vehicle.misc,
        }
        
        s_list = []
        o_list = []

        for record, driver_name, driver_position in pagination.items:
            entry = {
                "id": record.id,
                "fuel_requisition_no": record.fuel_requisition_no,
                "vehicle_id": record.vehicle_id,
                "requested_by": record.requested_by,
                "driver_name": driver_name,
                "driver_position": driver_position,
                "branch_id": record.branch_id,
                "actual_fuel_beg_l": record.actual_fuel_beg_l,
                "actual_fuel_endl": record.actual_fuel_endl,
                "supplier_vendor_name": record.supplier_vendor_name,
                "no_of_ltrs": record.no_of_ltrs,
                "prev_costltr": record.prev_costltr,
                "activity_type": record.activity_type,
                "crewoccupants1": record.crewoccupants1,
                "crewoccupants2": record.crewoccupants2,
                "status": record.status,
                "last_fuel_recordltrs": record.last_fuel_recordltrs,
                "destination": record.destination,
                "so_theoactl_end_l": record.so_theoactl_end_l,
                "misc": record.misc,
                "date": record.date.strftime("%Y-%m-%d %H:%M:%S") if record.date else None
            }

            try:
                val = float(record.so_theoactl_end_l)
                if val > 0:
                    o_list.append(entry)
                else:
                    s_list.append(entry)
            except (TypeError, ValueError):
                pass

        return {
            "type": "success",
            "vehicle_id": int(vehicle_id),
            "vehicle": vehicle_data,
            "vehicle_id": int(vehicle_id),
            "s": s_list,
            "o": o_list,
            "pagination": {
                "current_page": current_page,
                "total_pages": pagination.pages,
                "total_results": pagination.total
            }
        }

    except Exception as e:
        return {"type": "error", "message": str(e)}



@api_handles.route('/updateFuelReqStatus', methods=['POST'])
@login_required
def updateFuelReqStatus():
    try:
        if not is_admin():
            return jsonify({'type': 'error', 'message': 'Unauthorized'})

        request_id = request.form.get("request_id")
        status = request.form.get("status")

        if not all([request_id, status]):
            return jsonify({'type': 'error', 'message': 'Missing required fields'})

        record = FuelRequisitionRecords.query.get(request_id)
        if not record:
            return jsonify({'type': 'error', 'message': 'Record not found'})

        record.status = status
        db.session.commit()

        return jsonify({'type': 'success', 'message': 'Status updated successfully'})

    except Exception as e:
        db.session.rollback()
        return jsonify({'type': 'error', 'message': str(e)})



@api_handles.route('/remove_fuel_request_file', methods=['POST'])
@login_required
def remove_fuel_request_file():
    if not is_admin():
        return {"type": "error", "message": "No permission to perform this action"}

    try:
        request_id = request.form.get("request_id")
        if not request_id:
            return {"type": "error", "message": "Missing request_id"}

        record = FuelRequisitionRecords.query.get(int(request_id))
        if not record:
            return {"type": "error", "message": "Fuel requisition record not found"}

        if record.status == "approved":
            return {"type": "error", "message": "Cannot delete an approved fuel requisition record"}

        db.session.delete(record)
        db.session.commit()

        return {"type": "success", "message": "Fuel requisition record removed successfully!"}

    except Exception as e:
        db.session.rollback()
        return {"type": "error", "message": str(e)}



# Report generation goes Below ========================================

def parse_accounting_notation(value):
    if value is None:
        return 0.0
    value = str(value).strip()
    if not value:
        return 0.0
    if value.startswith("(") and value.endswith(")"):
        try:
            return float(value[1:-1])
        except ValueError:
            return 0.0
    try:
        return -float(value)
    except ValueError:
        return 0.0


def to_float(val):
    try:
        return float(val) if val not in (None, "", "--") else 0.0
    except (ValueError, TypeError):
        return 0.0

def get_consumption_status(excess_val, has_data=True):
    if not has_data:
        return ""
    if excess_val > 0.5:
        return "HIGH CONSUMPTION"
    elif excess_val < -0.5:
        return "FUEL SAVING"
    else:
        return "NORMAL"


def parse_destination(destination_str):
    if not destination_str:
        return ""
    try:
        parsed = json.loads(destination_str)
        flat = []
        for item in parsed:
            if isinstance(item, list):
                flat.extend(item)
            else:
                flat.append(item)
        return ", ".join(str(x) for x in flat)
    except (ValueError, TypeError):
        return destination_str


def parse_sli_slr(c1, c2=None):
    if not c1 and c2:
        return ""
    try:
        combined = c1
        if c2:
            combined = combined + ", "+ c2
        return combined
    except (ValueError, TypeError):
        return None



@api_handles.route('/fuel_monitoring_report', methods=['POST', 'GET'])
@login_required
def fuel_monitoring_report():
    try:
        date_range = request.form.get("date_range") or request.args.get("date_range")

        if date_range:
            parts = [p.strip() for p in date_range.split(",")]
            date1_str = parts[0]
            date2_str = parts[1] if len(parts) > 1 else parts[0]
            date_from = datetime.strptime(date1_str, "%Y-%m-%d")
            date_to = datetime.strptime(date2_str, "%Y-%m-%d")
        else:
            today = manila_time()
            date_from = today.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            date_to = today

        # make end date inclusive of the whole day
        date_to = date_to.replace(hour=23, minute=59, second=59, microsecond=999999)

        records_query = db.session.query(
            FuelRequisitionRecords,
            DriverCrew.name.label("driver_name"),
            Vehicles.plate_no.label("vehicle_plate_no"),
            Vehicles.average_km.label("vehicle_average_km")
        ).outerjoin(
            DriverCrew, FuelRequisitionRecords.requested_by == DriverCrew.id
        ).outerjoin(
            Vehicles, FuelRequisitionRecords.vehicle_id == Vehicles.id
        ).filter(
            FuelRequisitionRecords.date >= date_from,
            FuelRequisitionRecords.date <= date_to
        ).order_by(
            FuelRequisitionRecords.date.asc()
        ).all()

        report_data = []

        for record, driver_name, vehicle_plate_no, vehicle_average_km in records_query:

            raw_json = {}
            if record.json_data:
                try:
                    raw_json = json.loads(record.json_data)
                except (ValueError, TypeError):
                    raw_json = {}

            # Odometer - pulled from last_fuel_recordltrs: [[prev_odo, curr_odo]]
            beg_odometer = "--"
            end_odometer = "--"
            last_fuel_record = raw_json.get("last_fuel_recordltrs")
            if last_fuel_record:
                try:
                    parsed_odo = json.loads(last_fuel_record)
                    beg_odometer = parsed_odo[0][0]
                    end_odometer = parsed_odo[0][1]
                except (ValueError, TypeError, IndexError):
                    pass

            beg_fuel = to_float(raw_json.get("actual_fuel_beg_l", record.actual_fuel_beg_l))
            end_fuel = to_float(raw_json.get("actual_fuel_endl", record.actual_fuel_endl))
            fuel_added = to_float(raw_json.get("no_of_ltrs", record.no_of_ltrs))
            fuel_rate = to_float(raw_json.get("prev_costltr", record.prev_costltr))
            standard_kml = to_float(raw_json.get("average_kml", vehicle_average_km))
            total_km = to_float(raw_json.get("dist_travelled_kms"))
            expected_fuel_used_l = to_float(raw_json.get("est_fuel_consumed"))

            # Actual fuel used ("Fuel Consumed") has no stored field - computed
            actual_fuel_used_l = beg_fuel + fuel_added - end_fuel
            actual_kml = (total_km / end_fuel) if end_fuel else 0.0
            fuel_purchase_amount = fuel_added * fuel_rate

            # Excess/(Savings) L already stored as so_theoactl_end_l in accounting notation
            excess_savings_l = parse_accounting_notation(
                raw_json.get("so_theoactl_end_l", record.so_theoactl_end_l)
            )
            
            # has_data mirrors the Excel T2="" check - true empty/missing excess value
            raw_excess = raw_json.get("so_theoactl_end_l", record.so_theoactl_end_l)
            has_excess_data = raw_excess not in (None, "")

            consumption_status = get_consumption_status(excess_savings_l, has_excess_data)
            
            
            excess_savings_php = excess_savings_l * fuel_rate

            report_data.append({
                "date": record.date.strftime("%Y-%m-%d") if record.date else None,
                "plate_no": vehicle_plate_no,
                "file_no":record.fuel_requisition_no,
                "driver": driver_name,
                "sli_slr": None,
                "activity": record.activity_type,
                "destination": parse_destination(record.destination),
                "fuel_type": None,
                "beg_fuel_l": beg_fuel,
                "fuel_added_l": fuel_added,
                "end_fuel_l": end_fuel,
                "actual_fuel_used_l": round(actual_fuel_used_l, 2),
                "fuel_rate": fuel_rate,
                "fuel_purchase_amount": round(fuel_purchase_amount, 2),
                "beg_odometer": beg_odometer,
                "end_odometer": end_odometer,
                "total_km": total_km,
                "standard_kml": standard_kml,
                "expected_fuel_used_l": expected_fuel_used_l,
                "actual_kml": round(actual_kml, 2),
                "excess_savings_l": excess_savings_l,
                "excess_savings_php": round(excess_savings_php, 2),
                "status": record.status,
                "consumption_status": consumption_status,
            })

        return {
            "type": "success",
            "date_from": date_from.strftime("%Y-%m-%d"),
            "date_to": date_to.strftime("%Y-%m-%d"),
            "count": len(report_data),
            "data": report_data
        }

    except Exception as e:
        db.session.rollback()
        return {"type": "error", "message": str(e)}


def _build_monthly_summary(report_data):
    groups = {}
    order = []

    for row in report_data:
        key = (row["plate_no"], row["driver"])
        if key not in groups:
            groups[key] = {
                "plate_no": row["plate_no"],
                "driver": row["driver"],
                "total_km": 0.0,
                "actual_fuel_used_l": 0.0,
                "fuel_purchase_amount": 0.0,
                "standard_kml": row["standard_kml"],
            }
            order.append(key)
        groups[key]["total_km"] += to_float(row["total_km"])
        groups[key]["actual_fuel_used_l"] += to_float(row["actual_fuel_used_l"])
        groups[key]["fuel_purchase_amount"] += to_float(row["fuel_purchase_amount"])

    summary_data = []
    for key in order:
        g = groups[key]
        standard_kml = g["standard_kml"]
        total_km = g["total_km"]
        actual_fuel_used_l = g["actual_fuel_used_l"]
        
        total_fuel_purchase_amount = g['fuel_purchase_amount']

        expected_fuel_used_l = (total_km / standard_kml) if standard_kml else 0.0
        excess_savings_l = actual_fuel_used_l - expected_fuel_used_l
        avg_actual_kml = (total_km / actual_fuel_used_l) if actual_fuel_used_l else 0.0

        if excess_savings_l > 0.5:
            assessment = "HIGHER FUEL USE"
        elif excess_savings_l < -0.5:
            assessment = "FUEL SAVING"
        else:
            assessment = "NORMAL"

        summary_data.append({
            "plate_no": g["plate_no"],
            "driver": g["driver"],
            "total_km": round(total_km, 2),
            "actual_fuel_used_l": round(actual_fuel_used_l, 2),
            "expected_fuel_used_l": round(expected_fuel_used_l, 2),
            "excess_savings_l": round(excess_savings_l, 2),
            "avg_actual_kml": round(avg_actual_kml, 2),
            "assessment": assessment,
            "total_fuel_purchase_amount": total_fuel_purchase_amount
        })

    return summary_data

# For Excel Styles ====================

HEADER_FILL = PatternFill(start_color="1F4E79", end_color="1F4E79", fill_type="solid")
HEADER_FONT = Font(color="FFFFFF", bold=True)


def _write_sheet(ws, headers, rows, col_keys):
    ws.append(headers)
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    for row in rows:
        ws.append([row.get(k, "") for k in col_keys])

    for col_idx, key in enumerate(col_keys, start=1):
        max_len = len(headers[col_idx - 1])
        for row in rows:
            max_len = max(max_len, len(str(row.get(key, ""))))
        ws.column_dimensions[get_column_letter(col_idx)].width = min(max_len + 4, 40)

    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions


@api_handles.route('/get_fuel_monitoring_report_file', methods=['POST', 'GET'])
@login_required
def get_fuel_monitoring_report_file():
    try:
        date_range = request.form.get("date_range") or request.args.get("date_range")

        if date_range:
            parts = [p.strip() for p in date_range.split(",")]
            date1_str = parts[0]
            date2_str = parts[1] if len(parts) > 1 else parts[0]
            date_from = datetime.strptime(date1_str, "%Y-%m-%d")
            date_to = datetime.strptime(date2_str, "%Y-%m-%d")
        else:
            today = manila_time()
            date_from = today.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            date_to = today
        date_to = date_to.replace(hour=23, minute=59, second=59, microsecond=999999)

        records_query = db.session.query(
            FuelRequisitionRecords,
            DriverCrew.name.label("driver_name"),
            Vehicles.plate_no.label("vehicle_plate_no"),
            Vehicles.average_km.label("vehicle_average_km"),
            Vehicles.fuel_type.label("vehicle_fuel_type")
        ).outerjoin(
            DriverCrew, FuelRequisitionRecords.requested_by == DriverCrew.id
        ).outerjoin(
            Vehicles, FuelRequisitionRecords.vehicle_id == Vehicles.id
        ).filter(
            FuelRequisitionRecords.date >= date_from,
            FuelRequisitionRecords.date <= date_to
        ).order_by(
            FuelRequisitionRecords.date.asc()
        ).all()

        report_data = []

        for record, driver_name, vehicle_plate_no, vehicle_average_km, vehicle_fuel_type in records_query:
            raw_json = {}
            if record.json_data:
                try:
                    raw_json = json.loads(record.json_data)
                except (ValueError, TypeError):
                    raw_json = {}

            beg_odometer = "--"
            end_odometer = "--"
            last_fuel_record = raw_json.get("last_fuel_recordltrs")
            if last_fuel_record:
                try:
                    parsed_odo = json.loads(last_fuel_record)
                    beg_odometer = parsed_odo[0][0]
                    end_odometer = parsed_odo[0][1]
                except (ValueError, TypeError, IndexError):
                    pass

            beg_fuel = to_float(raw_json.get("actual_fuel_beg_l", record.actual_fuel_beg_l))
            end_fuel = to_float(raw_json.get("actual_fuel_endl", record.actual_fuel_endl))
            fuel_added = to_float(raw_json.get("no_of_ltrs", record.no_of_ltrs))
            fuel_rate = to_float(raw_json.get("prev_costltr", record.prev_costltr))
            standard_kml = to_float(raw_json.get("average_kml", vehicle_average_km))
            origin_data = raw_json.get("origin", "--")
            
            invoice_no_data = record.invoice_no
            
            
            total_km = to_float(raw_json.get("dist_travelled_kms"))
            expected_fuel_used_l = to_float(raw_json.get("est_fuel_consumed"))

            actual_fuel_used_l = beg_fuel + fuel_added - end_fuel
            actual_kml = (total_km / end_fuel) if end_fuel else 0.0
            fuel_purchase_amount = fuel_added * fuel_rate

            excess_savings_l = actual_fuel_used_l - expected_fuel_used_l
            excess_savings_php = excess_savings_l * fuel_rate

            consumption_status = get_consumption_status(excess_savings_l, has_data=True)
            
            
            date_str = record.date.strftime("%m/%d/%Y") if record.date else None
            plate_no_value = str(vehicle_plate_no).replace(" ", "") if vehicle_plate_no else None
            
            account_title = f"FUEL - {plate_no_value}"
            
            report_data.append({
                "date": date_str,
                "plate_no": plate_no_value,
                "driver": driver_name,
                "sli_slr": parse_sli_slr(record.crewoccupants1, record.crewoccupants2),
                "activity": record.activity_type,
                "origin": origin_data,
                "destination": parse_destination(record.destination),
                "fuel_type": vehicle_fuel_type,
                "beg_fuel_l": beg_fuel,
                "fuel_added_l": fuel_added,
                "end_fuel_l": end_fuel,
                "actual_fuel_used_l": round(actual_fuel_used_l, 2),
                "fuel_rate": fuel_rate,
                "invoice_no": invoice_no_data,
                "fuel_purchase_amount": round(fuel_purchase_amount, 2),
                "beg_odometer": beg_odometer,
                "end_odometer": end_odometer,
                "total_km": total_km,
                "standard_kml": standard_kml,
                "expected_fuel_used_l": expected_fuel_used_l,
                "actual_kml": round(actual_kml, 2),
                "excess_savings_l": excess_savings_l,
                "excess_savings_php": round(excess_savings_php, 2),
                "status": record.status,
                "consumption_status": consumption_status,
                "file_no": record.fuel_requisition_no,
                "account_title": account_title,
            })

        summary_data = _build_monthly_summary(report_data)

        wb = Workbook()

        ws1 = wb.active
        ws1.title = "Fuel Monitoring Report"
        daily_headers = [
            "Date", "Plate No.", "Driver", "SLI/SLR", "Activity", "Origin", "Destination",
            "Fuel Type", "Beg. Fuel (L)", "Fuel Added (L)", "End. Fuel (L)",
            "Actual Fuel Used (L)", "Fuel Rate", "Fuel Purchase Amount", "Invoice No.", 
            "Beg. Odometer", "End. Odometer", "Total KM", "Standard Km/L",
            "Expected Fuel Used (L)", "Actual Km/L", "Excess/(Savings) L",
            "Excess/(Savings) ₱", "Status", "Account Title"
        ]
        daily_keys = [
            "date", "plate_no", "driver", "sli_slr", "activity", "origin", "destination",
            "fuel_type", "beg_fuel_l", "fuel_added_l", "end_fuel_l",
            "actual_fuel_used_l", "fuel_rate", "fuel_purchase_amount", "invoice_no", 
            "beg_odometer", "end_odometer", "total_km", "standard_kml",
            "expected_fuel_used_l", "actual_kml", "excess_savings_l",
            "excess_savings_php", "consumption_status", "account_title"
        ]
        _write_sheet(ws1, daily_headers, report_data, daily_keys)
        

        title_lines = [
            "LEYTENET POWERED BY CONVERGE",
            "FUEL MONITORING",
            f"FOR THE PERIOD {format_period_label(date_from, date_to)}"
        ]
        offset = len(title_lines) + 1
        header_row = offset + 1

        ws1.insert_rows(1, amount=offset)
        for i, line in enumerate(title_lines, start=1):
            ws1.cell(row=i, column=1, value=line)

        if ws1.freeze_panes:
            col, row = coordinate_from_string(ws1.freeze_panes)
            ws1.freeze_panes = f"{col}{row + offset}"
        else:
            ws1.freeze_panes = f"A{header_row + 1}"

        if ws1.auto_filter.ref:
            ws1.auto_filter.ref = f"A{header_row}:{get_column_letter(ws1.max_column)}{ws1.max_row}"

        for merged in ws1.merged_cells.ranges:
            merged.shift(row_shift=offset)
                
        
        
        ws2 = wb.create_sheet("Monthly Summary")
        summary_headers = [
            "Plate No.", "Driver", "Total KM", "Actual Fuel Used (L)",
            "Expected Fuel Used (L)", "Excess/(Savings) L", "Avg. Actual Km/L", "Total Ammount ₱",
            "Assessment"
        ]
        summary_keys = [
            "plate_no", "driver", "total_km", "actual_fuel_used_l",
            "expected_fuel_used_l", "excess_savings_l", "avg_actual_kml", "total_fuel_purchase_amount",
            "assessment"
        ]
        _write_sheet(ws2, summary_headers, summary_data, summary_keys)

        output = io.BytesIO()
        wb.save(output)
        output.seek(0)

        filename = f"Fuel_Monitoring_Report_{date_from.strftime('%Y-%m-%d')}_to_{date_to.strftime('%Y-%m-%d')}.xlsx"

        return send_file(
            output,
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            as_attachment=True,
            download_name=filename
        )

    except Exception as e:
        db.session.rollback()
        return {"type": "error", "message": str(e)}
 

def format_period_label(date_from, date_to):
    months = {
        1: "JAN.", 2: "FEB.", 3: "MAR.", 4: "APR.", 5: "MAY", 6: "JUNE",
        7: "JULY", 8: "AUG.", 9: "SEPT.", 10: "OCT.", 11: "NOV.", 12: "DEC."
    }
    m1 = months[date_from.month]
    m2 = months[date_to.month]

    if date_from.date() == date_to.date():
        return f"{m1} {date_from.day}, {date_from.year}"
    if date_from.year != date_to.year:
        return f"{m1} {date_from.day}, {date_from.year} - {m2} {date_to.day}, {date_to.year}"
    if date_from.month != date_to.month:
        return f"{m1} {date_from.day} - {m2} {date_to.day}, {date_to.year}"
    return f"{m1} {date_from.day}-{date_to.day}, {date_to.year}"
# ================================
# Fuel Requisition Section End
# ================================


# ================================
# Company Section Start
# ================================


@api_handles.route('/list_companies', methods=['POST', 'GET'])
def list_companies():
    try:
        current_page = int(request.form.get("page") or 1)
    except ValueError:
        current_page = 1
    per_page = 40

    query = Company.query

    # Search
    search = request.form.get("search")
    if search:
        search_term = f"%{search}%"
        query = query.filter(
            db.or_(
                Company.name.ilike(search_term),
                Company.address.ilike(search_term),
            )
        )

    # Sorting
    sortby = request.form.get("sort") or None
    order = request.form.get("order_by", "asc").lower() or None
    if sortby and hasattr(Company, sortby):
        sort_column = getattr(Company, sortby)
        if order == "desc":
            query = query.order_by(desc(sort_column))
        else:
            query = query.order_by(asc(sort_column))
    else:
        query = query.order_by(Company.name.asc())

    # Pagination
    pagination = query.paginate(page=current_page, per_page=per_page, error_out=False)
    companies = pagination.items
    total_pages = pagination.pages
    total_results = pagination.total

    company_list = []
    for c in companies:
        company_list.append({
            'id': c.id,
            'name': c.name,
            'logo_link': c.logo_link,
            'address': c.address,
            'date': c.date.isoformat() if c.date else None
        })

    return {
        "type": "success",
        "companies": company_list,
        "pagination_data": {
            "current_page": current_page,
            "total_pages": total_pages,
            "total_results": total_results
        }
    }

 
 
@api_handles.route('/add_company', methods=['POST'])
@login_required
def add_company():
    if not is_admin(2):
        return {"type": "error", "message": "No permission to perform this action"}

    try:
        
        name = request.form.get('name')
        logo_link = request.form.get('logo_link')
        address = request.form.get('address')

        new_company = Company(
            name=name,
            logo_link=logo_link,
            address=address
        )
        db.session.add(new_company)
        db.session.commit()
        return jsonify({'type': 'success', 'id': new_company.id, 'message': "New Entry Was Added"})
    except Exception as e:
        db.session.rollback()
        return jsonify({'type': 'error', 'message': str(e)})



@api_handles.route('/edit_company', methods=['POST'])
@login_required
def edit_company():
    if not is_admin(2):
        return {"type": "error", "message": "No permission to perform this action"}

    try:
        company_id = request.form.get('id')
        company = Company.query.get(company_id)
        if not company:
            return jsonify({'type': 'error', 'message': 'Company not found'})

        company.name = request.form.get('name') or company.name
        company.logo_link = request.form.get('logo_link') or company.logo_link
        company.address = request.form.get('address') or company.address

        db.session.commit()
        return jsonify({'type': 'success', 'id': company.id, 'message': "Company was Updated!"})
    except Exception as e:
        db.session.rollback()
        return jsonify({'type': 'error', 'message': str(e)})
        
        


@api_handles.route('/get_company_by_id', methods=['POST'])
@login_required
def get_company_by_id():
    try:
        company_id = request.form.get('id')
        company = Company.query.get(company_id)
        if not company:
            return jsonify({'type': 'error', 'message': 'Company not found'})

        return jsonify({
            'type': 'success',
            'data': {
                'id': company.id,
                'name': company.name,
                'logo_link': company.logo_link,
                'address': company.address,
                'date': company.date.isoformat() if company.date else None
            }
        })
    except Exception as e:
        return jsonify({'type': 'error', 'message': str(e)})



@api_handles.route('/remove_company', methods=['POST'])
@login_required
def remove_company():
    if not is_admin(2):
        return {"type": "error", "message": "No permission to perform this action"}
 
    try:
        company_id = request.form.get('id')
        company = Company.query.get(company_id)
        if not company:
            return jsonify({'type': 'error', 'message': 'Company not found'})

        db.session.delete(company)
        db.session.commit()
        return jsonify({'type': 'success', 'message': 'Company removed successfully'})
    except Exception as e:
        db.session.rollback()
        return jsonify({'type': 'error', 'message': str(e)})

 
# ================================
# Company Section End
# ================================





# =============================
# Notifications Section Start ===
# =============================
@api_handles.route('/notification_list', methods=['GET', 'POST'])
@login_required
def get_my_notifications_():
    page = request.form.get('page', 1, type=int)
    per_page = request.form.get('per_page', 25, type=int)

    notifications = (
        Notification.query
        .filter(Notification.user_id == current_user.user_id, Notification.status != "deleted")
        .order_by(Notification.date.desc())
        .paginate(page=page, per_page=per_page, error_out=False)
    )

    data = {
        'notifications': [
            {
                'id': notif.id,
                'type': notif.type,
                'json_data': notif.json_data,
                'date': notif.date,
                'seen': notif.seen
            }
            for notif in notifications.items
        ],
        'total': notifications.total,
        'pages': notifications.pages,
        'current_page': notifications.page
    }

    return jsonify(data)




@api_handles.route('/delete_notification', methods=['POST'])
@login_required
def delete_notification():
    c_id = request.form.get("notif_id")
    notification = Notification.query.get(c_id)

    if notification is None:
        return jsonify({'type': 'error', 'message': 'Notification not found.'})

    # Ensure the current user owns this notification
    if notification.user_id != current_user.user_id:
        return jsonify({'type': 'error', 'message': 'Unauthorized action.'})
    
    notification.status = "deleted"
    
    db.session.commit()

    return jsonify({'type': 'success', 'message': 'Notification removed successfully!'})


@api_handles.route('/see_notify', methods=['POST'])
def mark_notification_seen():
    notif_id = request.form.get('notif_id', type=int)

    if notif_id is None:
        return jsonify({'type': 'error', 'message': 'Notification ID is required.'}), 400

    # Query for the notification
    notification = Notification.query.get(notif_id)

    if notification is None:
        return jsonify({'type': 'error', 'message': 'Notification not found.'})

    notification.seen = 1
    db.session.commit()

    return jsonify({'type': 'success', 'message': 'Notification marked as seen.'})




@api_handles.route('/notification_count', methods=['GET', 'POST'])
def get_notification_count():
    if not current_user.is_authenticated:
        return jsonify({'type': 'error', 'message': 'User not authenticated'})

    now = manila_time()
    last_tagged = session.get('last_active_tag')

    should_update = (
        last_tagged is None or
        now - datetime.fromisoformat(last_tagged) >= timedelta(minutes=5)
    )

    if should_update:
        try:
            current_user.last_active = now
            db.session.commit()
            session['last_active_tag'] = now.isoformat()
        except Exception:
            db.session.rollback()

    total_count = (
        Notification.query
        .filter(Notification.user_id == current_user.user_id, Notification.status != "deleted")
        .count()
    )

    unseen_count = (
        Notification.query
        .filter(
            Notification.user_id == current_user.user_id,
            Notification.seen == 0,
            Notification.status != "deleted"
        )
        .count()
    )

    data = {
        'type': 'success',
        'total_notifications': total_count,
        'unseen_notifications': unseen_count
    }

    return jsonify(data)



@api_handles.route('/mark_all_notifications_read', methods=['POST'])
@login_required
def mark_all_notifications_read():
    notifications = Notification.query.filter_by(
        user_id=current_user.user_id,
        seen=0
    ).all()

    for notif in notifications:
        notif.seen = 1

    db.session.commit()

    return {
        "type": "success",
        "message": "All notifications marked as read."
    }


def add_notification(title, details, notif_type='notificaton', user_id=None, extras=""):
    # Create the json_data as a JSON string
    json_data = json.dumps({
        'title': title,
        'details': details,
        'extra': extras,
    })


    # Create a new notification instance
    new_notification = Notification(
        type=notif_type,
        json_data=json_data,
        user_id=user_id,
    )


    # Add to the database
    db.session.add(new_notification)
    db.session.commit()

    return new_notification



# =============================
# Notifications Section End ===
# =============================


# =============================
# Configuration Process Start ===
# =============================

@api_handles.route('/save_config', methods=['POST'])
@login_required
def save_config():

    if not is_admin():
         return jsonify({"type": "error", "message": "No permission to perform this action"})

    try:
        config_data = request.form.get("config_data")

        if not config_data:
            return jsonify({"type": "error", "message": "Missing config_data"})
        
        # Try to parse the string to ensure it's valid JSON
        parsed_data = json.loads(config_data)

        config_path = os.path.join(os.getcwd(), 'config.json')

        with open(config_path, 'w') as config_file:
            json.dump(parsed_data, config_file, indent=4)
        load_config()
        return jsonify({"type": "success", "message": "Config saved successfully"})

    except json.JSONDecodeError:
        return jsonify({"type": "error", "message": "Invalid JSON format"})
    except Exception as e:
        return jsonify({"type": "error", "message": str(e)})



@api_handles.route('/get_config', methods=['POST'])
def get_config():
    try:
        config_path = os.path.join(os.getcwd(), 'config.json')

        if not os.path.exists(config_path):
            return jsonify({"type": "error", "message": "Config file not found"})

        with open(config_path, 'r') as config_file:
            config_data = json.load(config_file)

        return jsonify({"type": "success", "data": config_data})

    except Exception as e:
        return jsonify({"type": "error", "message": str(e)})


def load_config():
    global CONFIG_DATA
    config_path = os.path.join(os.getcwd(), 'config.json')

    if os.path.exists(config_path):
        try:
            with open(config_path, 'r') as config_file:
                CONFIG_DATA = json.load(config_file)
        except Exception as e:
            print(f"Error loading config: {e}")
            CONFIG_DATA = {}
    else:
        CONFIG_DATA = {}
        
    print(" [INFO] Config Loaded to Global")
    print(CONFIG_DATA)
    
load_config()


# =============================
# Configuration Process End ===
# =============================




# ================================
# Other Section
# ================================
def is_admin(*allowed_types):
    types = allowed_types if allowed_types else (1,)
    return current_user.type in types



@api_handles.route('/get_common_approver_names', methods=['POST','GET'])
def get_common_approver_names(min_occurrences=1, limit=50):

    recent_purchases = PurchaseRequests.query.filter(
        PurchaseRequests.approved_by.isnot(None)
    ).order_by(
        PurchaseRequests.purchase_id.desc()
    ).limit(limit).all()

    recent_orders = PurchaseOrder.query.filter(
        PurchaseOrder.approved_by.isnot(None)
    ).order_by(
        PurchaseOrder.order_id.desc()
    ).limit(limit).all()

    approved_by_values = [p.approved_by for p in recent_purchases]
    approved_by_values += [o.approved_by for o in recent_orders]

    name_counter = Counter()

    for raw_value in approved_by_values:
        try:
            approvers = json.loads(raw_value)
        except (json.JSONDecodeError, TypeError):
            continue

        for entry in approvers:
            try:
                position, name = entry
                if name:
                    name_counter[name] += 1
            except (ValueError, TypeError):
                continue

    common_names = [
        (name, count) for name, count in name_counter.most_common()
        if count >= min_occurrences
    ]

    return common_names
    
    


@api_handles.route('/get_logo_assets', methods=['GET','POST'])
@login_required
def get_logo_assets():
    try:
        logo_dir = os.path.join(
            current_app.root_path,
            'static', 'images', 'logos'
        )
        
        allowed_extensions = {'.png', '.jpg', '.jpeg', '.gif', '.svg', '.webp'}
        
        files = [
            f for f in os.listdir(logo_dir)
            if os.path.isfile(os.path.join(logo_dir, f))
            and os.path.splitext(f)[1].lower() in allowed_extensions
        ]
        
        return jsonify({'type': 'success', 'files': files})
    
    except Exception as e:
        return jsonify({'type': 'error', 'message': str(e)})
        


@api_handles.route('/remove_logo_asset', methods=['POST','GET'])
@login_required
def remove_logo_asset():
    if not is_admin():
        return jsonify({'type': 'error', 'message': 'Unauthorized'})
    
    try:
        filename = request.form.get('filename') or request.args.get('filename')
        
        if not filename:
            return jsonify({'type': 'error', 'message': 'No filename provided'})
        
        safe_name = secure_filename(filename)
        
        if not safe_name:
            return jsonify({'type': 'error', 'message': 'Invalid filename'})
        
        allowed_extensions = {'.png', '.jpg', '.jpeg', '.gif', '.svg', '.webp'}
        if os.path.splitext(safe_name)[1].lower() not in allowed_extensions:
            return jsonify({'type': 'error', 'message': 'Invalid file type'})

        logo_dir = os.path.join(current_app.root_path, 'static', 'images', 'logos')
        target = os.path.join(logo_dir, safe_name)

        # Ensures that resolved path is still inside the logo_dir
        if not os.path.abspath(target).startswith(os.path.abspath(logo_dir)):
            return jsonify({'type': 'error', 'message': 'Invalid file path'})

        if not os.path.isfile(target):
            return jsonify({'type': 'error', 'message': 'File not found'})

        os.remove(target)
        return jsonify({'type': 'success', 'message': f'{safe_name} has been removed'})
    
    except Exception as e:
        return jsonify({'type': 'error', 'message': str(e)})
        
        
# ================================
# Other Section End
# ================================




# ================================
# Some Section
# ================================


# ================================
# Some Section End
# ================================

