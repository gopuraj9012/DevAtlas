using System.Web.Mvc;
using CrystalDecisions.CrystalReports.Engine;
using Microsoft.Reporting.WebForms;

namespace Shop.Web.Controllers
{
    public class ReportController : Controller
    {
        private readonly Shop.Data.SalesRepository _repo = new Shop.Data.SalesRepository();

        public ActionResult Detail(int id)
        {
            var report = new LocalReport();
            report.ReportPath = Server.MapPath("~/Reports/SalesDetail.rdlc");
            report.DataSources.Add(new ReportDataSource("Detail", _repo.GetDetail(id)));
            return File(report.Render("PDF"), "application/pdf");
        }

        public ActionResult Invoice(int id)
        {
            var doc = new ReportDocument();
            doc.Load(Server.MapPath("~/Reports/Invoice.rpt"));
            doc.SetDataSource(_repo.InvoiceData(id));
            doc.SetDatabaseLogon("rpt", "Secret2", "sql01", "Billing");
            return File(doc.ExportToStream(CrystalDecisions.Shared.ExportFormatType.PortableDocFormat), "application/pdf");
        }
    }
}
