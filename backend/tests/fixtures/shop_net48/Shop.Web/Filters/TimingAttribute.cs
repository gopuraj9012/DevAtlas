using System.Diagnostics;
using System.Web.Mvc;

namespace Shop.Web.Filters
{
    public class TimingAttribute : ActionFilterAttribute
    {
        public override void OnActionExecuting(ActionExecutingContext filterContext)
        {
            filterContext.HttpContext.Items["sw"] = Stopwatch.StartNew();
        }
    }
}
