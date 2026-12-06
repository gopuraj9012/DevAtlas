using System.Net;
using System.Web.Mvc;
using Shop.Core;

namespace Shop.Web.Controllers
{
    public class HomeController : Controller
    {
        private readonly IOrderService _orders;

        public HomeController(IOrderService orders)
        {
            _orders = orders;
        }

        [OutputCache(Duration = 30)]
        public ActionResult Index()
        {
            ViewBag.Title = "Shop";
            return View();
        }

        public ActionResult Order(int? id)
        {
            if (id == null) return new HttpStatusCodeResult(HttpStatusCode.BadRequest);
            var order = _orders.Find(id.Value);
            if (order == null) return HttpNotFound();
            if (Request.IsAjaxRequest()) return Json(order, JsonRequestBehavior.AllowGet);
            return Json(order, JsonRequestBehavior.AllowGet);
        }

        [HttpPost, ValidateInput(false)]
        public ActionResult Search([Bind(Include = "Customer")] Order filter)
        {
            var q = Request.QueryString["q"];
            return RedirectToAction("Index");
        }
    }
}
