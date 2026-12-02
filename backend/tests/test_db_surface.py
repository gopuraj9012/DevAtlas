"""Database surface extracted from SQL scripts, EDMX, DbContexts and data-access code."""
from code_index import build_code_index
from db_surface import parse_edmx, parse_sql

H = "headers"

SQL_TABLES = """-- schema
CREATE TABLE [dbo].[Customers] (
    [CustomerId] INT IDENTITY (1, 1) NOT NULL,
    [Name] NVARCHAR (160) NOT NULL,
    [Email] NVARCHAR(254) NULL,
    CONSTRAINT [PK_Customers] PRIMARY KEY CLUSTERED ([CustomerId] ASC)
);
GO
CREATE TABLE dbo.Orders (
    OrderId INT NOT NULL PRIMARY KEY,
    CustomerId INT NOT NULL REFERENCES dbo.Customers (CustomerId),
    Total DECIMAL(18, 2) NOT NULL,
    CONSTRAINT FK_Orders_Status FOREIGN KEY (StatusId) REFERENCES [dbo].[OrderStatus] ([StatusId])
)
GO
CREATE TYPE dbo.OrderLineType AS TABLE (Sku NVARCHAR(40), Qty INT)
GO
"""
SQL_PROCS = """CREATE PROCEDURE [dbo].[usp_SaveOrder]
    @OrderId INT OUTPUT,
    @CustomerId INT,
    @Lines dbo.OrderLineType READONLY,
    @Total DECIMAL(18,2) = 0
AS
BEGIN
    /* writes the header then the lines */
    ;WITH Existing AS (SELECT OrderId FROM dbo.Orders WHERE OrderId = @OrderId)
    UPDATE dbo.Orders SET Total = @Total WHERE OrderId IN (SELECT OrderId FROM Existing);
    INSERT INTO dbo.OrderLines (OrderId, Sku, Qty) SELECT @OrderId, Sku, Qty FROM @Lines;
    EXEC dbo.usp_Audit @OrderId;
END
GO
CREATE OR ALTER PROCEDURE dbo.usp_Audit @Id INT AS INSERT INTO dbo.AuditLog (Id) VALUES (@Id)
GO
create procedure GetCustomers as select CustomerId, Name from Customers
GO
CREATE VIEW dbo.vOrderTotals AS SELECT o.CustomerId, SUM(o.Total) AS Total FROM dbo.Orders o JOIN dbo.Customers c ON c.CustomerId = o.CustomerId GROUP BY o.CustomerId
GO
CREATE FUNCTION dbo.fn_OrderCount (@CustomerId INT) RETURNS INT AS BEGIN RETURN (SELECT COUNT(*) FROM dbo.Orders WHERE CustomerId = @CustomerId) END
GO
CREATE TRIGGER trg_Orders_Audit ON dbo.Orders AFTER INSERT AS INSERT INTO dbo.AuditLog (Id) SELECT OrderId FROM inserted
GO
"""
EDMX = """<?xml version="1.0" encoding="utf-8"?>
<edmx:Edmx Version="3.0" xmlns:edmx="http://schemas.microsoft.com/ado/2009/11/edmx">
  <edmx:Runtime>
    <edmx:StorageModels>
      <Schema Namespace="ShopModel.Store" Provider="System.Data.SqlClient">
        <EntityType Name="Products"><Key><PropertyRef Name="ProductId" /></Key>
          <Property Name="ProductId" Type="int" Nullable="false" /><Property Name="Title" Type="nvarchar" MaxLength="200" />
        </EntityType>
        <Function Name="usp_GetProduct" Aggregate="false" BuiltIn="false" NiladicFunction="false" IsComposable="false" Schema="dbo">
          <Parameter Name="ProductId" Type="int" Mode="In" />
        </Function>
        <EntityContainer Name="ShopModelStoreContainer">
          <EntitySet Name="Products" EntityType="Self.Products" Schema="dbo" store:Type="Tables" />
        </EntityContainer>
      </Schema>
    </edmx:StorageModels>
    <edmx:Mappings>
      <Mapping Space="C-S">
        <EntityContainerMapping StorageEntityContainer="ShopModelStoreContainer" CdmEntityContainer="ShopEntities">
          <EntitySetMapping Name="ProductSet"><EntityTypeMapping TypeName="ShopModel.Product"><MappingFragment StoreEntitySet="Products" /></EntityTypeMapping></EntitySetMapping>
          <FunctionImportMapping FunctionImportName="GetProduct" FunctionName="ShopModel.Store.usp_GetProduct" />
        </EntityContainerMapping>
      </Mapping>
    </edmx:Mappings>
  </edmx:Runtime>
</edmx:Edmx>"""

FILES = [
    {"path": "Shop.Database/Shop.Database.sqlproj", "content": "<Project><ItemGroup><Build Include=\"dbo/Tables.sql\" /></ItemGroup></Project>"},
    {"path": "Shop.Database/dbo/Tables.sql", "content": SQL_TABLES},
    {"path": "Shop.Database/dbo/Procs.sql", "content": SQL_PROCS},
    {"path": "Shop.Web/Shop.Web.csproj", "content": "<Project ToolsVersion=\"15.0\" />"},
    {"path": "Shop.Web/Model.edmx", "content": EDMX},
    {"path": "Shop.Web/Data/OrderRepository.cs", "content": """using System.Data;
using System.Data.SqlClient;
using Dapper;
namespace Shop.Data {
  public class OrderRepository {
    private const string SaveProc = "usp_SaveOrder";
    public void Save(int id) {
      using (var cmd = new SqlCommand(SaveProc, _conn)) {
        cmd.CommandType = CommandType.StoredProcedure;
        cmd.ExecuteNonQuery();
      }
    }
    public void Load(int id) {
      var cmd = _conn.CreateCommand();
      cmd.CommandType = CommandType.StoredProcedure;
      cmd.CommandText = "GetCustomers";
      cmd.ExecuteReader();
    }
    public object Totals() {
      return _conn.Query<OrderTotal>(@"SELECT CustomerId, Total
                                       FROM dbo.vOrderTotals WHERE Total > @min", new { min = 10 });
    }
    public void Legacy(int id) {
      SqlHelper.ExecuteNonQuery(_cs, CommandType.StoredProcedure, "PurgeOldOrders", new SqlParameter("@Id", id));
    }
    // new SqlCommand("usp_Commented") is ignored
    private SqlConnection _conn; private string _cs;
  }
}"""},
    {"path": "Shop.Web/Data/ShopEntities.cs", "content": """using System.Data.Entity;
namespace Shop.Data {
  public partial class ShopEntities : DbContext {
    public virtual DbSet<Product> ProductSet { get; set; }
    public virtual DbSet<Customer> Customers { get; set; }
  }
  public class ProductService {
    private readonly ShopEntities _db = new ShopEntities();
    public void Rename(int id) { var p = _db.ProductSet.Find(id); _db.SaveChanges(); }
    public void Add(Product p) { _db.ProductSet.Add(p); }
    public object One(int id) { return _db.GetProduct(id); }
  }
  public class Product { public int ProductId { get; set; } public string Title { get; set; } }
  public class Customer { public int CustomerId { get; set; } }
}"""},
    {"path": "Modern/Modern.csproj", "content": '<Project Sdk="Microsoft.NET.Sdk" />'},
    {"path": "Modern/AppDb.cs", "content": """using Microsoft.EntityFrameworkCore;
public class AppDb : DbContext {
    public DbSet<Invoice> Invoices => Set<Invoice>();
    public DbSet<Payment> Payments { get; set; }
    protected override void OnModelCreating(ModelBuilder b) {
        b.Entity<Invoice>().ToTable("tblInvoice", "billing");
    }
}
[Table("PAYMENTS")]
public class Payment { public int Id { get; set; } public decimal Amount { get; set; } public List<Invoice> Invoices { get; set; } }
public class Invoice { public int Id { get; set; } public string Number { get; set; } }
public class InvoiceService {
    private readonly AppDb _context;
    public void Create(Invoice i) { _context.Invoices.Add(i); }
    public void Pay(Payment p) { _context.Payments.Update(p); }
}"""},
]


def test_parse_sql_objects():
    objs = {o["name"]: o for o in parse_sql("x.sql", SQL_TABLES + SQL_PROCS, "Shop")}
    cust = objs["Customers"]
    assert [c["name"] for c in cust["columns"]] == ["CustomerId", "Name", "Email"]
    assert cust["columns"][0] == {"name": "CustomerId", "type": "INT", "nullable": False, "identity": True, "pk": True}
    assert cust["columns"][2]["nullable"] is True
    orders = objs["Orders"]
    assert {fk["table"] for fk in orders["foreign_keys"]} == {"Customers", "OrderStatus"}
    assert objs["OrderLineType"]["kind"] == "table_type"
    save = objs["usp_SaveOrder"]
    assert save["kind"] == "procedure" and save["line"] == 18
    assert [(p["name"], p["direction"]) for p in save["parameters"]] == [("@OrderId", "out"), ("@CustomerId", "in"), ("@Lines", "in"), ("@Total", "in")]
    assert save["parameters"][2].get("readonly") is True
    assert set(save["writes"]) == {"Orders", "OrderLines"} and save["execs"] == ["usp_Audit"] and "Existing" not in save["reads"]
    assert objs["GetCustomers"]["reads"] == ["Customers"]
    assert set(objs["vOrderTotals"]["reads"]) == {"Orders", "Customers"}
    assert objs["fn_OrderCount"]["kind"] == "function" and objs["fn_OrderCount"]["returns"] == "INT"
    assert objs["trg_Orders_Audit"]["on_table"] == "Orders" and objs["trg_Orders_Audit"]["writes"] == ["AuditLog"]


def test_parse_edmx():
    objs, sets, imports = parse_edmx("Model.edmx", EDMX)
    prod = next(o for o in objs if o["name"] == "Products")
    assert prod["kind"] == "table" and [c["name"] for c in prod["columns"]] == ["ProductId", "Title"] and prod["columns"][0]["pk"]
    proc = next(o for o in objs if o["name"] == "usp_GetProduct")
    assert proc["kind"] == "procedure" and proc["parameters"] == [{"name": "@ProductId", "type": "int", "direction": "in"}]
    assert sets == {"productset": "Products"} and imports == {"GetProduct": "usp_GetProduct"}


def test_surface_links_code_to_database():
    code = build_code_index(FILES)
    db = code["db"]
    objs = {(o["kind"], o["name"]): o for o in db["objects"]}

    def users(kind, name, access=None):
        return sorted(u["label"] for u in objs[(kind, name)]["used_by"] if access is None or u["kind"] == access)

    # ADO.NET with a constant, CommandText, SqlHelper, Dapper SQL text
    assert users("procedure", "usp_SaveOrder") == ["OrderRepository.Save"]
    assert objs[("procedure", "usp_SaveOrder")]["used_by"][0]["via"] == "ado"
    assert users("procedure", "GetCustomers") == ["OrderRepository.Load"]
    purge = objs[("procedure", "PurgeOldOrders")]
    assert users("procedure", "PurgeOldOrders") == ["OrderRepository.Legacy"] and purge["defined"] is False
    assert users("view", "vOrderTotals", "read") == ["OrderRepository.Totals"]
    assert ("procedure", "usp_Commented") not in objs
    # procedures -> tables, and the tables see them
    orders = objs[("table", "Orders")]
    assert {(v["name"], v["access"]) for v in orders["via_procedures"]} >= {("usp_SaveOrder", "write"), ("vOrderTotals", "read"), ("fn_OrderCount", "read")}
    assert objs[("procedure", "usp_Audit")]["called_by_procedures"] == ["usp_SaveOrder"]
    # EDMX: set name -> store table, function import call -> procedure
    assert users("table", "Products") == ["ProductService.Add", "ProductService.Rename"]
    assert users("table", "Products", "write") == ["ProductService.Add"]
    assert users("procedure", "usp_GetProduct") == ["ProductService.One"]
    assert sorted(objs[("table", "Products")]["sources"]) == ["edmx", "ef"]
    # EF Core: ToTable with schema, [Table] attribute, columns from the entity
    inv = objs[("table", "tblInvoice")]
    assert inv["schema"] == "billing" and users("table", "tblInvoice", "write") == ["InvoiceService.Create"]
    assert [c["name"] for c in inv["columns"]] == ["Id", "Number"]
    pay = objs[("table", "PAYMENTS")]
    assert users("table", "PAYMENTS") == ["InvoiceService.Pay"] and [c["name"] for c in pay["columns"]] == ["Id", "Amount"]
    ctx = {c["name"]: c for c in db["contexts"]}
    assert {s["name"]: s["table"] for s in ctx["AppDb"]["sets"]} == {"Invoices": "tblInvoice", "Payments": "PAYMENTS"}
    assert {s["name"]: s["how"] for s in ctx["ShopEntities"]["sets"]}["ProductSet"] == "EDMX mapping"
    s = db["summary"]
    assert {d["name"]: d["source"] for d in s["databases"]}["Shop.Database"] == "sqlproj"
    assert s["procedures_unused"] == 0 and s["called_not_defined"] >= 1
    # the method's own data access now includes the procedure, so Ask the codebase sees it too
    save = next(m for t in code["types"] if t["name"] == "OrderRepository" for m in t["members"] if m["name"] == "Save")
    assert {"kind": "proc", "target": "usp_SaveOrder", "via": "ado", "line": 8} in save["data_access"]


def test_database_endpoint(client, maintainer, member, db):
    r = client.post("/api/ingest", json={"files": FILES}, **{H: maintainer[H]})
    assert r.status_code == 200, r.text
    cb = r.json()["code"]["codebase"]
    slug = r.json()["projects"][0]["slug"]
    j = client.get(f"/api/projects/{slug}/code/database", **{H: member[H]}).json()
    assert j["summary"]["procedures"] >= 5 and any(o["name"] == "usp_SaveOrder" and o["used_by"] for o in j["objects"])
    for coll in ("code_types", "code_views", "code_meta", "code_entries", "code_db"):
        db[coll].delete_many({"codebase": cb})
    db.projects.delete_many({"codebase": cb})
    db.articles.delete_many({"project": {"$in": [p["name"] for p in r.json()["projects"]]}})
