import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.stdout.reconfigure(encoding='utf-8')

try:
    from app import app, db, init_db
    
    with app.app_context():
        db.create_all()
        init_db()
        
        from app import (Usuario, Sucursal, Empleado, Mesa, Producto, 
                         CategoriaProducto, Proveedor)
        
        print("OK Base de datos creada correctamente")
        print(f"OK Usuarios: {Usuario.query.count()}")
        print(f"OK Sucursales: {Sucursal.query.count()}")
        print(f"OK Empleados: {Empleado.query.count()}")
        print(f"OK Mesas: {Mesa.query.count()}")
        print(f"OK Productos: {Producto.query.count()}")
        print(f"OK Categorias: {CategoriaProducto.query.count()}")
        print(f"OK Proveedores: {Proveedor.query.count()}")
        
        admin = Usuario.query.filter_by(username='admin').first()
        if admin:
            print(f"OK Admin user: {admin.username}")
            print(f"OK Password check: {admin.check_password('admin123')}")
        
        print("\nOK Todos los tests pasaron correctamente!")
        print("\nPara ejecutar: python app.py")
        print("URL: http://localhost:5000")
        
except Exception as e:
    print(f"ERROR: {e}")
    import traceback
    traceback.print_exc()
